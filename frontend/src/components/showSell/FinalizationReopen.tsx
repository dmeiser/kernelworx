import React, { useState } from 'react';
import { useMutation } from '@apollo/client/react';
import { Alert, Button, Card, CardContent, Chip, Stack, TextField, Typography } from '@mui/material';
import { REOPEN_SHOW_AND_SELL } from '../../lib/graphql';
import { finalizationStateLabel } from '../../lib/finalization';
import { createWriteIntent, refreshQuery } from '../../lib/units';
import { ErrorNote } from '../ErrorAlert';
import type { GqlReopenShowAndSellMutation, GqlReopenShowAndSellMutationVariables } from '../../types/graphql-generated';

import { reopenedVersionOf, write } from './finalizationModel';
import type { Event, Version, VersionDetail, WriteNoticeState } from './finalizationModel';
import { WriteNotice } from './FinalizationApprovalNotices';

export const ReopenFinalization: React.FC<{
  event: Event;
  versions: readonly Version[];
  onChanged: () => Promise<unknown>;
  onWritten: () => void;
}> = ({ event, versions, onChanged, onWritten }) => {
  const [reason, setReason] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<WriteNoticeState>(null);
  const [done, setDone] = useState<VersionDetail | null>(null);
  const intent = React.useRef(createWriteIntent());
  const [reopen, { loading }] = useMutation<GqlReopenShowAndSellMutation, GqlReopenShowAndSellMutationVariables>(
    REOPEN_SHOW_AND_SELL,
  );
  const current = versions.find((version) => version.status === 'APPROVED');

  const submit = async (): Promise<void> => {
    const trimmed = reason.trim();
    if (trimmed === '') {
      setConfirming(false);
      setError('Say why the approved version is being set aside. The reason is kept on it permanently.');
      return;
    }
    const outcome = await write(
      () =>
        reopen({
          variables: {
            input: {
              showAndSellId: event.showAndSellId,
              reason: trimmed,
              version: { expectedVersion: event.version },
              idempotency: {
                idempotencyKey: intent.current.keyFor({
                  showAndSellId: event.showAndSellId,
                  reason: trimmed,
                  expectedVersion: event.version,
                }),
              },
            },
          },
        }),
      setError,
      setNotice,
      'Could not reopen this event.',
      (result) => setDone(reopenedVersionOf(result)),
    );
    if (outcome === 'ok') {
      onWritten();
      intent.current.reset();
    }
    setReason('');
    setConfirming(false);
    await refreshQuery(onChanged);
  };

  return (
    <Card variant="outlined" sx={{ mb: 2 }} data-testid="reopen-card">
      <CardContent>
        <ReopenHeader current={current} />
        <Typography color="text.secondary" gutterBottom>
          Approved credit is suspended and every version is kept; sales, work, obligations and returned stock are
          untouched. A reopened event is corrected and approved again as a new version.
        </Typography>
        <WriteNotice notice={notice} eventVersion={event.version} context="reopen" />
        <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap alignItems="center">
          <TextField
            size="small"
            value={reason}
            onChange={(input) => setReason(input.target.value)}
            disabled={loading}
            inputProps={{ 'data-testid': 'reopen-reason', 'aria-label': 'Reason for reopening this event' }}
            sx={{ width: 320 }}
          />
          <Button
            variant="outlined"
            color="warning"
            onClick={() => setConfirming(true)}
            disabled={loading || reason.trim() === ''}
            data-testid="reopen-request"
          >
            Reopen for correction
          </Button>
        </Stack>
        {confirming ? (
          <ReopenConfirm
            loading={loading}
            reason={reason}
            current={current}
            onYes={() => void submit()}
            onNo={() => setConfirming(false)}
          />
        ) : null}
        <ErrorNote message={error} />
        <ReopenedNotice version={done} />
      </CardContent>
    </Card>
  );
};

const ReopenHeader: React.FC<{ current: Version | undefined }> = ({ current }) => (
  <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
    <Typography variant="subtitle1" data-testid="reopen-current-version">
      Finalized with version {current?.versionNumber ?? 'none'}
    </Typography>
    <Chip label={finalizationStateLabel(current?.status)} data-testid="reopen-state-chip" />
  </Stack>
);

const ReopenConfirm: React.FC<{
  loading: boolean;
  reason: string;
  current: Version | undefined;
  onYes: () => void;
  onNo: () => void;
}> = ({ loading, reason, current, onYes, onNo }) => (
  <Alert severity="warning" sx={{ mt: 1 }} data-testid="reopen-confirm">
    <Typography gutterBottom>
      Reopening suspends version {current?.versionNumber ?? ''}. Its credit stops counting toward totals the moment it
      is set aside, and this reason stays on that version permanently: “{reason.trim()}”.
    </Typography>
    <Stack direction="row" spacing={1}>
      <Button variant="contained" color="warning" onClick={onYes} disabled={loading} data-testid="reopen-confirm-yes">
        {loading ? 'Reopening…' : 'Yes, reopen it'}
      </Button>
      <Button onClick={onNo} data-testid="reopen-confirm-no">
        Cancel
      </Button>
    </Stack>
  </Alert>
);

const ReopenedNotice: React.FC<{ version: VersionDetail | null }> = ({ version }) => {
  if (version === null) return null;
  return (
    <Typography variant="body2" color="text.secondary" data-testid="reopen-done" sx={{ pt: 1 }}>
      Reopened: version {version.versionNumber} is {finalizationStateLabel(version.status).toLowerCase()}, and its
      credit no longer counts toward totals.
    </Typography>
  );
};
