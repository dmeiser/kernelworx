import React, { useState } from 'react';
import { useQuery } from '@apollo/client/react';
import { Alert, Box, Button, Card, CardContent, Chip, Stack, Table, TableBody, TableCell, TableHead, TableRow, Typography } from '@mui/material';
import { GET_SHOW_AND_SELL_FINALIZATION } from '../../lib/graphql';
import { centsLabel, finalizationStateLabel } from '../../lib/finalization';
import { formatInstant, splitMethodLabel } from '../../lib/showSell';
import { ConnectionRestNotice } from '../ConnectionRestNotice';
import { ErrorAlert } from '../ErrorAlert';
import { LoadingState } from '../LoadingState';
import { QueryGate } from '../QueryGate';

import type { Event, Version, VersionDetail } from './finalizationModel';
import { useVersionHistory } from './useFinalizationQueries';

export const FinalizationHistory: React.FC<{
  event: Event;
  versions: ReturnType<typeof useVersionHistory>;
  timezone: string;
  revision: number;
}> = ({ event, versions, timezone, revision }) => {
  const [selected, setSelected] = useState<string | null>(null);
  const gate = historyGate(versions);
  if (gate !== null) return gate;
  return (
    <Stack spacing={2}>
      <HistoryTable versions={versions.rest.items} selected={selected} onSelect={setSelected} timezone={timezone} />
      <ConnectionRestNotice loading={versions.rest.loadingRest} failed={versions.rest.failedRest} />
      <VersionDetailCard
        key={`${selected ?? 'none'}#${revision}`}
        event={event}
        selected={selected}
        timezone={timezone}
      />
    </Stack>
  );
};

function historyGate(versions: ReturnType<typeof useVersionHistory>): React.ReactElement | null {
  if (versions.query.error) return <ErrorAlert message="Could not read this event's version history." />;
  if (versions.query.loading && versions.rest.items.length === 0) return <LoadingState minHeight="200px" />;
  if (versions.rest.items.length === 0) {
    return (
      <Alert severity="info" data-testid="history-empty">
        This event has no approved version yet. History begins with the first approval.
      </Alert>
    );
  }
  return null;
}

const HistoryTable: React.FC<{
  versions: readonly Version[];
  selected: string | null;
  onSelect: (finalizationId: string) => void;
  timezone: string;
}> = ({ versions, selected, onSelect, timezone }) => (
  <Box sx={{ overflowX: 'auto' }}>
    <Table size="small" aria-label="Finalization versions">
      <TableHead>
        <TableRow>
          <TableCell>Version</TableCell>
          <TableCell>State</TableCell>
          <TableCell>Approved</TableCell>
          <TableCell>Replaces</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {versions.map((version) => (
          <HistoryRow
            key={version.finalizationId}
            version={version}
            selected={selected === version.finalizationId}
            onSelect={onSelect}
            timezone={timezone}
          />
        ))}
      </TableBody>
    </Table>
  </Box>
);

const HistoryRow: React.FC<{
  version: Version;
  selected: boolean;
  onSelect: (finalizationId: string) => void;
  timezone: string;
}> = ({ version, selected, onSelect, timezone }) => (
  <TableRow data-testid={`history-row-${version.versionNumber}`}>
    <TableCell>
      <Button
        onClick={() => onSelect(version.finalizationId)}
        aria-current={selected ? 'true' : undefined}
        data-testid={`history-select-${version.versionNumber}`}
      >
        {version.versionNumber}
      </Button>
    </TableCell>
    <TableCell data-testid={`history-state-${version.versionNumber}`}>
      {finalizationStateLabel(version.status)}
    </TableCell>
    <TableCell data-testid={`history-approved-${version.versionNumber}`}>
      {formatInstant(version.approvedAt, timezone)}
    </TableCell>
    <TableCell data-testid={`history-previous-${version.versionNumber}`}>
      {version.previousFinalizationId ? 'the version before it' : 'nothing — this was the first approval'}
    </TableCell>
  </TableRow>
);

const VersionDetailCard: React.FC<{ event: Event; selected: string | null; timezone: string }> = ({
  event,
  selected,
  timezone,
}) => {
  const detail = useQuery(GET_SHOW_AND_SELL_FINALIZATION, {
    variables: { showAndSellId: event.showAndSellId, finalizationId: selected ?? '' },
    skip: selected === null,
  });
  if (selected === null) {
    return (
      <Typography color="text.secondary" data-testid="history-prompt">
        Choose a version to read exactly what that approval recorded: the pool, the cash count, and who acted.
      </Typography>
    );
  }
  if (detail.error) {
    return <ErrorAlert message="Could not read that version." data-testid="history-detail-failed" />;
  }
  return (
    <QueryGate
      query={detail}
      loading={<LoadingState minHeight="160px" />}
      failure={<ErrorAlert message="Could not read that version." data-testid="history-detail-failed" />}
    >
      <VersionOrMissing
        version={
          (detail.data as { showAndSellFinalization?: VersionDetail | null } | undefined)?.showAndSellFinalization
        }
        timezone={timezone}
      />
    </QueryGate>
  );
};

const VersionOrMissing: React.FC<{ version: VersionDetail | null | undefined; timezone: string }> = ({
  version,
  timezone,
}) => {
  if (version === null || version === undefined) {
    return (
      <ErrorAlert
        message="That version is no longer recorded for this event. Nothing here was changed."
        data-testid="history-detail-missing"
      />
    );
  }
  return <VersionRecord version={version} timezone={timezone} />;
};

const VersionRecord: React.FC<{ version: VersionDetail; timezone: string }> = ({ version, timezone }) => {
  return (
    <Card variant="outlined" data-testid={`version-record-${version.versionNumber}`}>
      <CardContent>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
          <Typography variant="subtitle1">Version {version.versionNumber}</Typography>
          <Chip label={finalizationStateLabel(version.status)} data-testid={`version-state-${version.versionNumber}`} />
        </Stack>
        <Stack spacing={0.5}>
          <Typography data-testid={`version-pool-${version.versionNumber}`}>
            Pool {centsLabel(version.wholePoolCents)} · {splitMethodLabel(version.splitMethod)}
          </Typography>
          <VersionCash version={version} />
          <VersionActor version={version} timezone={timezone} />
          <VersionSuspension version={version} timezone={timezone} />
        </Stack>
      </CardContent>
    </Card>
  );
};

const VersionCash: React.FC<{ version: VersionDetail }> = ({ version }) => (
  <Stack spacing={0.25}>
    <Typography color="text.secondary" data-testid={`version-cash-${version.versionNumber}`}>
      Expected {centsLabel(version.cash.calculatedExpectedCents)} · adjustment{' '}
      {centsLabel(version.cash.manualAdjustmentCents)} to {centsLabel(version.cash.adjustedExpectedCents)} · counted{' '}
      {centsLabel(version.cash.actualCashCents)} · difference {centsLabel(version.cash.discrepancyCents)}
    </Typography>
    <VersionCashReason version={version} />
    <VersionCashExplanation version={version} />
  </Stack>
);

const VersionCashReason: React.FC<{ version: VersionDetail }> = ({ version }) =>
  version.cash.manualAdjustmentReason ? (
    <Typography color="text.secondary" data-testid={`version-cash-reason-${version.versionNumber}`}>
      Adjustment reason: {version.cash.manualAdjustmentReason}
    </Typography>
  ) : null;

const VersionCashExplanation: React.FC<{ version: VersionDetail }> = ({ version }) =>
  version.cash.discrepancyExplanation ? (
    <Typography color="text.secondary" data-testid={`version-cash-explanation-${version.versionNumber}`}>
      Difference explained: {version.cash.discrepancyExplanation}
    </Typography>
  ) : null;

const VersionActor: React.FC<{ version: VersionDetail; timezone: string }> = ({ version, timezone }) => (
  <Typography color="text.secondary" data-testid={`version-actor-${version.versionNumber}`}>
    Approved by {version.approvedByAccountId} at {formatInstant(version.approvedAt, timezone)}.
  </Typography>
);

const VersionSuspension: React.FC<{ version: VersionDetail; timezone: string }> = ({ version, timezone }) => {
  if (version.suspensionReason === null || version.suspensionReason === undefined) return null;
  return (
    <Typography color="text.secondary" data-testid={`version-suspension-${version.versionNumber}`}>
      Suspended by {version.suspendedByAccountId} at {formatInstant(String(version.suspendedAt), timezone)}:{' '}
      {version.suspensionReason}
    </Typography>
  );
};
