/**
 * UnitsPage - the caller's scout units (Show & Sell, slice 2).
 *
 * Lists every unit the caller holds an access grant to (MY_UNITS) in a
 * responsive card grid (1/2/3 columns across breakpoints) that mirrors the
 * My Scouts layout. Each UnitCard shows the unit's display name (or "Type
 * Number" fallback), type + number, city/state, admin count, and its latest
 * campaign, with direct actions to open the latest campaign, all campaigns,
 * or the unit's settings. Header actions open the Create Unit dialog and jump
 * to the shared accept-invite page in unit mode (/accept-invite/unit) to
 * redeem a unit invite.
 */

import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Button, Grid, Stack } from '@mui/material';
import { Add as AddIcon, CardGiftcard as RedeemInviteIcon } from '@mui/icons-material';

import { MY_UNITS } from '../lib/unitGraphql';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { CreateUnitDialog } from '../components/units/CreateUnitDialog';
import { UnitCard } from '../components/units/UnitCard';
import type { GqlUnitFieldsFragment } from '../types';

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

interface UnitListProps {
  units: GqlUnitFieldsFragment[];
}

/** The responsive unit card grid (My Scouts layout). */
const UnitList: React.FC<UnitListProps> = ({ units }) => (
  <Grid container spacing={2}>
    {units.map((unit) => (
      <Grid key={unit.unitId} size={{ xs: 12, sm: 6, md: 4 }}>
        <UnitCard unit={unit} />
      </Grid>
    ))}
  </Grid>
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
              void navigate('/accept-invite/unit');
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
