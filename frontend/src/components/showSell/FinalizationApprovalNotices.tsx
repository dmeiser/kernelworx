import React from 'react';
import { Alert, Box, Button, Card, CardContent, Stack, Typography } from '@mui/material';
import { centsLabel, finalizationStateLabel } from '../../lib/finalization';
import { ErrorNote } from '../ErrorAlert';

import type { Preview, Share, VersionDetail, WriteNoticeState } from './finalizationModel';

export const LookupStatusNotes: React.FC<{
  loading: boolean;
  catalogFailed: boolean;
  rosterFailed: boolean;
  restFailed: boolean;
  onRetryCatalog: () => void;
  onRetryRoster: () => void;
  onRetryRest: () => void;
}> = ({ loading, catalogFailed, rosterFailed, restFailed, onRetryCatalog, onRetryRoster, onRetryRest }) => (
  <>
    {loading ? (
      <Typography variant="body2" color="text.secondary" data-testid="finalization-names-loading">
        Loading Scout and product names…
      </Typography>
    ) : null}
    {catalogFailed ? (
      <Box data-testid="finalization-catalog-error">
        <ErrorNote message="Could not load the product catalog, so product names may be incomplete." />
        <Button size="small" onClick={onRetryCatalog} data-testid="finalization-catalog-retry">
          Retry catalog
        </Button>
      </Box>
    ) : null}
    {rosterFailed ? (
      <Box data-testid="finalization-roster-error">
        <ErrorNote message="Could not load the Scout roster, so Scout names may be incomplete." />
        <Button size="small" onClick={onRetryRoster} data-testid="finalization-roster-retry">
          Retry Scout roster
        </Button>
      </Box>
    ) : null}
    {restFailed ? (
      <Box data-testid="finalization-roster-rest-error">
        <ErrorNote message="Some Scout roster pages could not be loaded, so some Scout names may be incomplete." />
        <Button size="small" onClick={onRetryRest} data-testid="finalization-roster-rest-retry">
          Retry remaining Scouts
        </Button>
      </Box>
    ) : null}
  </>
);

export const WriteNotice: React.FC<{
  notice: WriteNoticeState;
  eventVersion: number;
  pictureVersion?: number;
  context?: 'approval' | 'reopen';
}> = ({ notice, eventVersion, pictureVersion, context = 'approval' }) => {
  if (notice === 'oversized') return <OversizedWriteNotice />;
  if (notice !== null) return <StaleWriteNotice context={context} />;
  return <PictureStaleNotice pictureVersion={pictureVersion} eventVersion={eventVersion} />;
};

const StaleWriteNotice: React.FC<{ context: 'approval' | 'reopen' }> = ({ context }) => (
  <Alert severity="warning" data-testid="finalization-stale-note">
    {context === 'reopen'
      ? 'This event was updated by someone else while this screen was open. Nothing was saved, and the reopen reason you entered has been cleared. Review the updated event details and re-enter your reason to try again.'
      : 'This event was updated by someone else while this screen was open. Nothing was saved, and your returns, rounding, and cash entries have been cleared. The latest figures are loaded below — please re-enter your answers and try again.'}
  </Alert>
);

const OversizedWriteNotice: React.FC = () => (
  <Alert severity="error" data-testid="finalization-oversized-note">
    This event is too large to save all at once, so nothing was saved. Refreshing the page will not help — try
    reducing its size (such as removing unused stock allocations, correcting or voiding unneeded sales or We Owe
    obligations, or clearing unneeded signups and confirmed work) and try again.
  </Alert>
);

export const MovedPictureNotice: React.FC<{ version: number | null }> = ({ version }) => {
  if (version === null) return null;
  return (
    <Alert severity="warning" data-testid="finalization-picture-moved">
      This event changed while this screen was open, so your returns, rounding, and cash entries have been cleared. A
      rounding draft you saved may already be recorded — please review the updated figures above and re-enter your
      answers before approving.
    </Alert>
  );
};

const PictureStaleNotice: React.FC<{ pictureVersion: number | undefined; eventVersion: number }> = ({
  pictureVersion,
  eventVersion,
}) => {
  if (pictureVersion === undefined || pictureVersion >= eventVersion) return null;
  return (
    <Alert severity="warning" data-testid="finalization-picture-stale-note">
      These figures are out of date because the event has changed since they loaded. Reload this page to load the
      latest figures before approving. Any unsaved entries on this form will be cleared.
    </Alert>
  );
};

export const PreviewSummary: React.FC<{ preview: Preview }> = ({ preview }) => (
  <Card variant="outlined" data-testid="finalization-preview">
    <CardContent>
      <Typography variant="subtitle1" gutterBottom>
        Pending picture, computed just now
      </Typography>
      <Stack direction="row" spacing={3} flexWrap="wrap" useFlexGap>
        <Typography data-testid="finalization-pool">Sales pool {centsLabel(preview.wholePoolCents)}</Typography>
        <UnassignedNotice unassignedCents={preview.unassignedCents} />
        <Typography data-testid="finalization-expected-cash">
          Expected cash {centsLabel(preview.cashPreview.calculatedExpectedCents)}
        </Typography>
        <ParticipantCount shares={preview.baseAllocations} />
      </Stack>
    </CardContent>
  </Card>
);

const UnassignedNotice: React.FC<{ unassignedCents: number }> = ({ unassignedCents }) => (
  <Typography data-testid="finalization-unassigned">
    {unassignedCents} leftover {unassignedCents === 1 ? 'cent' : 'cents'} from the split
  </Typography>
);

const ParticipantCount: React.FC<{ shares: readonly Share[] }> = ({ shares }) => (
  <Typography data-testid="finalization-participants">
    {shares.length} {shares.length === 1 ? 'Scout' : 'Scouts'} with confirmed work
  </Typography>
);

export const IssueList: React.FC<{ issues: string[] }> = ({ issues }) => {
  if (issues.length === 0) return null;
  return (
    <Alert severity="warning" data-testid="finalization-issues" aria-live="polite">
      <Typography gutterBottom>Approval is not available yet:</Typography>
      <ul>
        {issues.map((issue) => (
          <li key={issue}>{issue}</li>
        ))}
      </ul>
    </Alert>
  );
};

export const ApproveButton: React.FC<{ approving: boolean; blocked: boolean; onApprove: () => void }> = ({
  approving,
  blocked,
  onApprove,
}) => (
  <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap" useFlexGap>
    <Button variant="contained" onClick={onApprove} disabled={approving || blocked} data-testid="finalize-event">
      {approving ? 'Finalizing…' : 'Finalize and approve credit'}
    </Button>
    <Typography variant="body2" color="text.secondary" data-testid="finalization-version-note">
      Approval is one transaction: returns, cash and the rounding answer land together, or nothing does.
    </Typography>
  </Stack>
);

export const ApprovedNotice: React.FC<{ version: VersionDetail | null; onDismiss: () => void }> = ({ version, onDismiss }) => {
  if (version === null) return null;
  return (
    <Alert severity="success" data-testid="approved-notice" action={<Button onClick={onDismiss}>Dismiss</Button>}>
      Version {version.versionNumber} approved: {centsLabel(version.wholePoolCents)} split, credit is{' '}
      {finalizationStateLabel(version.status).toLowerCase()}.
    </Alert>
  );
};
