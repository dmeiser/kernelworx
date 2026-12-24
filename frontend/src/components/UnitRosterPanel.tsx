import React, { useState } from 'react';
import { useMutation, useQuery } from '@apollo/client/react';
import {
  Box,
  Button,
  Card,
  Chip,
  MenuItem,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import { LIST_UNIT_CAMPAIGN_ROSTER, REMOVE_UNIT_CAMPAIGN_MEMBERSHIP } from '../lib/graphql';
import { ConfirmDialog } from './ConfirmDialog';
import { ErrorAlert, ErrorNote } from './ErrorAlert';
import { LoadingState } from './LoadingState';
import { QueryGate } from './QueryGate';
import { ConnectionRestNotice } from './ConnectionRestNotice';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import { formatDate } from '../lib/api-utils';
import { campaignLabel, scoutLabel } from '../lib/inventory';
import { UNIT_PAGE_SIZE, newIdempotencyKey, notifyScoutCampaignJoinsChanged, refreshQuery } from '../lib/units';
import type {
  GqlListUnitCampaignRosterQuery,
  GqlMembershipStatus,
  GqlUnitCampaignMembership,
} from '../types/graphql-generated';

type StatusFilter = 'all' | 'active' | 'removed';

function toStatusFilter(status: StatusFilter): GqlMembershipStatus | undefined {
  if (status === 'all') return undefined;
  return status === 'active' ? 'ACTIVE' : 'REMOVED';
}

function rosterCount(rows: GqlUnitCampaignMembership[]): string {
  return `${rows.length} roster ${rows.length === 1 ? 'entry' : 'entries'}`;
}

interface PendingRemoval {
  membership: GqlUnitCampaignMembership;
  idempotencyKey: string;
}

interface UnitRosterPanelProps {
  unitCampaignId: string;
}

export const UnitRosterPanel: React.FC<UnitRosterPanelProps> = ({ unitCampaignId }) => {
  const [status, setStatus] = useState<StatusFilter>('all');
  const [pending, setPending] = useState<PendingRemoval | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const rosterFilter = { unitCampaignId, status: toStatusFilter(status) };
  const roster = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, {
    variables: { ...rosterFilter, page: { limit: UNIT_PAGE_SIZE } },
  });
  const [removeMembership, { loading }] = useMutation(REMOVE_UNIT_CAMPAIGN_MEMBERSHIP);
  const completeRoster = useCompleteConnection<GqlUnitCampaignMembership>(roster.data?.unitCampaignRoster, {
    query: LIST_UNIT_CAMPAIGN_ROSTER,
    field: 'unitCampaignRoster',
    limit: UNIT_PAGE_SIZE,
    variables: rosterFilter,
  });
  const rows = completeRoster.items;

  const handleRemove = async () => {
    if (!pending) return;
    const { membership, idempotencyKey } = pending;
    setPending(null);
    try {
      await removeMembership({
        variables: {
          input: {
            unitCampaignId: membership.unitCampaignId,
            campaignId: membership.campaignId,
            membershipVersion: { expectedVersion: membership.version },
            guardVersion: { expectedVersion: membership.guardVersion },
            idempotency: { idempotencyKey },
          },
        },
      });
      notifyScoutCampaignJoinsChanged();
    } catch (mutationError) {
      setActionError((mutationError as Error).message || 'That Scout could not be removed.');
    }
    await refreshQuery(() => completeRoster.refresh(() => roster.refetch()));
  };

  return (
    <QueryGate
      query={roster}
      loading={<LoadingState minHeight="200px" />}
      failure={<ErrorAlert message="Could not load this campaign's roster." />}
    >
      <RosterBody
        rest={{ loading: completeRoster.loadingRest, failed: completeRoster.failedRest }}
        rows={rows}
        status={status}
        onStatusChange={setStatus}
        actionError={actionError}
        loading={loading}
        pending={pending}
        onAskRemove={setPending}
        onCancelRemove={() => setPending(null)}
        onConfirmRemove={handleRemove}
      />
    </QueryGate>
  );
};

const RosterBody: React.FC<{
  rows: GqlUnitCampaignMembership[];
  status: StatusFilter;
  onStatusChange: (status: StatusFilter) => void;
  actionError: string | null;
  loading: boolean;
  pending: PendingRemoval | null;
  onAskRemove: (pending: PendingRemoval) => void;
  onCancelRemove: () => void;
  onConfirmRemove: () => Promise<void>;
  rest: { loading: boolean; failed: boolean };
}> = ({
  rest,
  rows,
  status,
  onStatusChange,
  actionError,
  loading,
  pending,
  onAskRemove,
  onCancelRemove,
  onConfirmRemove,
}) => (
  <Box sx={{ pt: 2 }}>
    <ErrorNote message={actionError} />
    <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 2 }}>
      <TextField
        select
        label="Show"
        value={status}
        onChange={(event) => onStatusChange(event.target.value as StatusFilter)}
        size="small"
        data-testid="roster-filter"
      >
        <MenuItem value="all">Everyone (including removed)</MenuItem>
        <MenuItem value="active">Active only</MenuItem>
        <MenuItem value="removed">Removed only</MenuItem>
      </TextField>
      <Typography variant="body2" color="text.secondary" data-testid="roster-count">
        {rosterCount(rows)}
      </Typography>
    </Stack>

    <ConnectionRestNotice loading={rest.loading} failed={rest.failed} />

    <Card variant="outlined">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>Scout</TableCell>
            <TableCell>Scout Campaign</TableCell>
            <TableCell>Status</TableCell>
            <TableCell>Joined</TableCell>
            <TableCell>Removed</TableCell>
            <TableCell align="right">Action</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {rows.map((membership) => (
            <RosterRow key={membership.profileId} membership={membership} onAskRemove={onAskRemove} />
          ))}
          {rows.length === 0 && <EmptyRosterRow />}
        </TableBody>
      </Table>
    </Card>

    <ConfirmDialog
      open={pending !== null}
      title="Remove this Scout from the campaign?"
      confirmLabel="Remove from campaign"
      confirmColor="error"
      isLoading={loading}
      onClose={onCancelRemove}
      onConfirm={onConfirmRemove}
    >
      <RemovalExplanation />
    </ConfirmDialog>
  </Box>
);

const RosterRow: React.FC<{
  membership: GqlUnitCampaignMembership;
  onAskRemove: (pending: PendingRemoval) => void;
}> = ({ membership, onAskRemove }) => (
  <TableRow data-testid={`roster-row-${membership.profileId}`}>
    <TableCell data-testid={`roster-scout-${membership.profileId}`}>{scoutLabel(membership)}</TableCell>
    <TableCell data-testid={`roster-campaign-${membership.profileId}`}>{campaignLabel(membership)}</TableCell>
    <TableCell data-testid={`roster-status-${membership.profileId}`}>
      <MembershipStatusChip status={membership.status} />
    </TableCell>
    <TableCell>{formatDate(membership.joinedAt, 'local') || membership.joinedAt}</TableCell>
    <TableCell data-testid={`roster-removed-${membership.profileId}`}>
      <RemovedNote membership={membership} />
    </TableCell>
    <TableCell align="right">
      <RosterAction membership={membership} onAskRemove={onAskRemove} />
    </TableCell>
  </TableRow>
);

const MembershipStatusChip: React.FC<{ status: GqlMembershipStatus }> = ({ status }) => (
  <Chip
    size="small"
    color={status === 'ACTIVE' ? 'success' : 'default'}
    label={status === 'ACTIVE' ? 'Joined' : 'Removed'}
  />
);

const RemovedNote: React.FC<{ membership: GqlUnitCampaignMembership }> = ({ membership }) => {
  if (!membership.removedAt) return <>—</>;
  return (
    <>{`${formatDate(membership.removedAt, 'local') || membership.removedAt} · ${membership.removedByAccountId ?? 'unknown'}`}</>
  );
};

const RosterAction: React.FC<{
  membership: GqlUnitCampaignMembership;
  onAskRemove: (pending: PendingRemoval) => void;
}> = ({ membership, onAskRemove }) => {
  const removable = membership.status === 'ACTIVE' && membership.guardVersion !== null;
  if (!removable) {
    return (
      <Typography variant="body2" color="text.secondary" data-testid={`no-action-${membership.profileId}`}>
        {membership.status === 'ACTIVE' ? 'Unavailable' : 'History kept'}
      </Typography>
    );
  }
  return (
    <Button
      size="small"
      color="error"
      onClick={() => onAskRemove({ membership, idempotencyKey: newIdempotencyKey() })}
      data-testid={`remove-member-${membership.profileId}`}
    >
      Remove
    </Button>
  );
};

const EmptyRosterRow: React.FC = () => (
  <TableRow>
    <TableCell colSpan={6}>
      <Box sx={{ p: 2 }}>
        <Typography color="text.secondary">No roster entries match this filter.</Typography>
      </Box>
    </TableCell>
  </TableRow>
);

const RemovalExplanation: React.FC = () => (
  <Typography>
    They stop being able to sign up for this campaign's events. Their existing orders, credit, work minutes, and
    Scout-held stock stay exactly as they are, and this roster keeps the entry with the removal date. They can rejoin
    later with the same join code.
  </Typography>
);
