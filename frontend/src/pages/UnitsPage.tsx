/**
 * UnitsPage - the caller's scout units (Show & Sell, slice 2).
 *
 * Lists every unit the caller holds an access grant to (MY_UNITS) with its
 * display name (or "Type Number" fallback), type + number, city/state, and
 * admin count, and links each row to /units/:unitId. Header actions open the
 * Create Unit dialog and jump to the shared accept-invite page in unit mode
 * (/accept-invite?mode=unit) to redeem a unit invite.
 */

import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Button, Card, CardContent, Chip, Stack, Typography } from '@mui/material';
import { Add as AddIcon, CardGiftcard as RedeemInviteIcon } from '@mui/icons-material';

import { MY_UNITS } from '../lib/unitGraphql';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { CreateUnitDialog } from '../components/units/CreateUnitDialog';
import type { GqlUnitFieldsFragment } from '../types';

/** Friendly name for a unit row: its displayName, or "Type Number". */
const getUnitDisplayName = (unit: GqlUnitFieldsFragment): string =>
  unit.displayName?.trim() || `${unit.unitType} ${unit.unitNumber}`;

interface HeaderActionsProps {
  onCreate: () => void;
  onRedeemInvite: () => void;
}

/** The page header's action buttons: create a unit or redeem an invite. */
const HeaderActions: React.FC<HeaderActionsProps> = ({ onCreate, onRedeemInvite }) => (
  <Stack direction="row" spacing={1} flexWrap="wrap">
    <Button variant="contained" startIcon={<AddIcon />} onClick={onCreate}>
      Create Unit
    </Button>
    <Button variant="outlined" startIcon={<RedeemInviteIcon />} onClick={onRedeemInvite}>
      Redeem Unit Invite
    </Button>
  </Stack>
);

interface UnitRowProps {
  unit: GqlUnitFieldsFragment;
}

/** One unit card: identity, location, admin count, and a link to its detail page. */
const UnitRow: React.FC<UnitRowProps> = ({ unit }) => {
  const navigate = useNavigate();
  const adminLabel = `${unit.adminCount} ${unit.adminCount === 1 ? 'admin' : 'admins'}`;

  return (
    <Card variant="outlined" sx={{ mb: 2 }}>
      <CardContent sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, flexWrap: 'wrap' }}>
        <Box sx={{ minWidth: 0 }}>
          <Typography variant="h6" noWrap>
            {getUnitDisplayName(unit)}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            {unit.unitType} {unit.unitNumber} · {unit.city}, {unit.state}
          </Typography>
          <Chip label={adminLabel} size="small" sx={{ mt: 1 }} />
        </Box>
        <Button
          variant="outlined"
          onClick={() => {
            void navigate(`/units/${unit.unitId}`);
          }}
        >
          View
        </Button>
      </CardContent>
    </Card>
  );
};

interface UnitListProps {
  units: GqlUnitFieldsFragment[];
}

/** The stacked unit cards. */
const UnitList: React.FC<UnitListProps> = ({ units }) => (
  <Stack spacing={0}>
    {units.map((unit) => (
      <UnitRow key={unit.unitId} unit={unit} />
    ))}
  </Stack>
);

interface UnitsContentProps {
  units: GqlUnitFieldsFragment[];
  onCreate: () => void;
}

/** Empty state or the unit list, depending on what the query returned. */
const UnitsContent: React.FC<UnitsContentProps> = ({ units, onCreate }) =>
  units.length === 0 ? (
    <EmptyState
      title="No Units Yet"
      message="Create your first unit, or redeem a unit invite to join one."
      actionLabel="Create Unit"
      onAction={onCreate}
    />
  ) : (
    <UnitList units={units} />
  );

const getErrorText = (err: unknown, fallback: string): string =>
  err instanceof Error && err.message ? err.message : fallback;

const getBackgroundError = (refetchError: string | null, queryError: Error | undefined): string | null =>
  refetchError ?? queryError?.message ?? null;

const RefreshErrorBanner: React.FC<{ message: string | null }> = ({ message }) =>
  message ? <ErrorAlert message={`Failed to refresh units: ${message}`} /> : null;

const getUnitsInitialState = (
  hasData: boolean,
  loading: boolean,
  error: Error | undefined,
): React.ReactNode | null => {
  if (hasData) {
    return null;
  }
  if (loading) {
    return <LoadingState />;
  }
  return error ? <ErrorAlert message={`Failed to load units: ${error.message}`} /> : null;
};

export const UnitsPage: React.FC = () => {
  const navigate = useNavigate();
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const [refetchError, setRefetchError] = useState<string | null>(null);

  const { data, loading, error, refetch } = useQuery<{ myUnits: GqlUnitFieldsFragment[] }>(MY_UNITS, {
    fetchPolicy: 'network-only',
  });

  const initialState = getUnitsInitialState(Boolean(data), loading, error);
  if (initialState) {
    return initialState;
  }

  const units = data?.myUnits ?? [];

  const handleCreated = () => {
    setRefetchError(null);
    void refetch().catch((err: unknown) => {
      setRefetchError(getErrorText(err, 'Failed to refresh units.'));
    });
  };

  return (
    <Box>
      <PageHeader
        title="Units"
        subtitle="Scout units you administer, with their campaigns, payment methods, and invites."
        action={
          <HeaderActions
            onCreate={() => setCreateDialogOpen(true)}
            onRedeemInvite={() => {
              void navigate('/accept-invite?mode=unit');
            }}
          />
        }
      />
      <RefreshErrorBanner message={getBackgroundError(refetchError, error)} />
      <UnitsContent units={units} onCreate={() => setCreateDialogOpen(true)} />
      <CreateUnitDialog
        open={createDialogOpen}
        onClose={() => setCreateDialogOpen(false)}
        onCreated={handleCreated}
      />
    </Box>
  );
};
