import React, { useMemo, useState } from 'react';
import { useApolloClient, useMutation, useQuery } from '@apollo/client/react';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import FileDownloadIcon from '@mui/icons-material/FileDownload';
import {
  CONFIRM_SHOW_AND_SELL_WORK,
  GET_SIGNUP_CALENDAR_DATA,
  LIST_SHOW_AND_SELL_SIGNUPS,
  LIST_UNIT_CAMPAIGN_ROSTER,
} from '../../lib/graphql';
import {
  SHOW_AND_SELL_PAGE_SIZE,
  acceptsWorkConfirmation,
  changedWorkLines,
  describeShowAndSellFailure,
  durationBySlot,
  reportWriteFailure,
  slotNameOf,
  sortBy,
  withIdempotency,
  workDraftsOf,
  workRowKey,
} from '../../lib/showSell';
import { buildInvite, downloadInvite, inviteFileName } from '../../lib/reportIcs';
import { UNIT_PAGE_SIZE, createWriteIntent, refreshQuery } from '../../lib/units';
import { scoutLabel } from '../../lib/inventory';
import { ConnectionRestNotice } from '../ConnectionRestNotice';
import { ErrorAlert, ErrorNote } from '../ErrorAlert';
import { LoadingState } from '../LoadingState';
import { QueryGate } from '../QueryGate';
import { useCompleteConnection } from '../../hooks/useCompleteConnection';
import type {
  GqlConfirmShowAndSellWorkMutation,
  GqlGetSignupCalendarDataQuery,
  GqlListShowAndSellSignupsQuery,
  GqlListUnitCampaignRosterQuery,
  GqlShowAndSellAdminFieldsFragment,
  GqlShowAndSellSignupFieldsFragment,
  GqlShowAndSellWorkPreviewFieldsFragment,
  GqlUnitCampaignMembershipFieldsFragment,
} from '../../types/graphql-generated';

type Event = GqlShowAndSellAdminFieldsFragment;
type Signup = GqlShowAndSellSignupFieldsFragment;
type WorkPreview = GqlShowAndSellWorkPreviewFieldsFragment;

const SIGNUP_VARIABLES = (showAndSellId: string) => ({
  showAndSellId,
  status: undefined,
  page: { limit: SHOW_AND_SELL_PAGE_SIZE },
});

const ROSTER_VARIABLES = (unitCampaignId: string) => ({
  unitCampaignId,
  status: undefined,
  page: { limit: UNIT_PAGE_SIZE },
});

export const SignupWorkBoard: React.FC<{
  event: Event;
  timezone: string;
  onChanged: () => Promise<unknown>;
}> = ({ event, timezone, onChanged }) => {
  const client = useApolloClient();
  const signups = useQuery<GqlListShowAndSellSignupsQuery>(LIST_SHOW_AND_SELL_SIGNUPS, {
    variables: SIGNUP_VARIABLES(event.showAndSellId),
  });
  const roster = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, {
    variables: ROSTER_VARIABLES(event.unitCampaignId),
  });
  const allSignups = useCompleteConnection<Signup>(signups.data?.showAndSellSignups, {
    query: LIST_SHOW_AND_SELL_SIGNUPS,
    field: 'showAndSellSignups',
    limit: SHOW_AND_SELL_PAGE_SIZE,
    variables: SIGNUP_VARIABLES(event.showAndSellId),
  });
  const allRoster = useCompleteConnection<GqlUnitCampaignMembershipFieldsFragment>(roster.data?.unitCampaignRoster, {
    query: LIST_UNIT_CAMPAIGN_ROSTER,
    field: 'unitCampaignRoster',
    limit: UNIT_PAGE_SIZE,
    variables: ROSTER_VARIABLES(event.unitCampaignId),
  });

  const names = useMemo(
    () => new Map(allRoster.items.map((member) => [member.profileId, member.scoutName])),
    [allRoster.items],
  );
  const durationOf = useMemo(() => durationBySlot(event), [event]);

  const [answered, setAnswered] = useState<Map<string, Signup>>(new Map());
  const rows = useMemo(
    () => sortBy(shownRows(allSignups.items, answered), (signup) => `${signup.slotId} ${signup.profileId}`),
    [allSignups.items, answered],
  );

  const [drafts, setDrafts] = useState<Map<string, string>>(new Map());
  const [preview, setPreview] = useState<WorkPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savedCount, setSavedCount] = useState<number | null>(null);
  const intent = React.useRef(createWriteIntent());
  const [confirmWork, { loading }] = useMutation<GqlConfirmShowAndSellWorkMutation>(CONFIRM_SHOW_AND_SELL_WORK);

  const writable = acceptsWorkConfirmation(event.status);

  const save = async () => {
    const collected = changedWorkLines(workDraftsOf(rows, drafts), rows, durationOf);
    if (collected.error !== null) {
      setError(collected.error);
      return;
    }
    if (collected.lines.length === 0) return;
    const body = {
      showAndSellId: event.showAndSellId,
      work: collected.lines,
      version: { expectedVersion: event.version },
    };
    try {
      const result = await confirmWork({ variables: { input: withIdempotency(body, intent.current) } });
      setPreview(previewOf(result));
      setAnswered((current) => answeredRows(current, writtenRows(result)));
      setSavedCount(collected.lines.length);
      setDrafts(new Map());
    } catch (mutationError) {
      setError(await reportWriteFailure(mutationError, 'Could not save the worked time.', onChanged));
      return;
    }
    await refreshQuery(async () => {
      await Promise.all([signups.refetch(), onChanged()]);
    });
  };

  const download = async (signup: Signup) => {
    setError(null);
    try {
      const invite = await readCalendarData(client, signup);
      downloadInvite(inviteFileName(invite), buildInvite(invite));
    } catch (calendarError) {
      setError(describeShowAndSellFailure(calendarError, 'Could not read the calendar data for this signup.'));
    }
  };

  return (
    <Box sx={{ pt: 2 }}>
      <Alert severity="info" sx={{ mb: 2 }} data-testid="signup-note">
        Confirmed work is what a Kernel saw, entered per Scout and per slot. Entering 0 takes a confirmation back.
        Worked minutes decide a split by worked time; they are not approved credit until the event is finalized.
      </Alert>
      {writable ? null : (
        <Alert severity="warning" sx={{ mb: 2 }} data-testid="work-locked-note">
          Worked time is entered while the event is running, after it ends, or while it is reopened for correction. This
          event’s state does not allow it.
        </Alert>
      )}
      <QueryGate
        query={signups}
        loading={<LoadingState minHeight="200px" />}
        failure={<ErrorAlert message="Could not load this event’s signups." />}
      >
        <SignupTable
          rows={rows}
          event={event}
          names={names}
          drafts={drafts}
          writable={writable}
          loading={loading}
          onDraft={(key, value) => setDrafts((current) => new Map(current).set(key, value))}
          onDownload={(signup) => void download(signup)}
        />
        <ConnectionRestNotice loading={allSignups.loadingRest} failed={allSignups.failedRest} />
      </QueryGate>
      {rows.length === 0 ? (
        <Typography color="text.secondary" data-testid="no-signups">
          No Scout has a place in this event yet.
        </Typography>
      ) : null}
      <ErrorNote message={error} />
      <Stack direction="row" spacing={2} sx={{ pt: 2 }} alignItems="center" flexWrap="wrap">
        <WorkSaveButton writable={writable} loading={loading} onSave={() => void save()} />
        <SavedCount count={savedCount} />
      </Stack>
      <WorkPreviewCard preview={preview} timezone={timezone} />
    </Box>
  );
};

function previewOf(result: { data?: GqlConfirmShowAndSellWorkMutation }): WorkPreview | null {
  const preview = result.data?.confirmShowAndSellWork?.preview;
  return (preview as WorkPreview | undefined) ?? null;
}

function writtenRows(result: { data?: GqlConfirmShowAndSellWorkMutation }): readonly Signup[] {
  return result.data?.confirmShowAndSellWork?.work ?? [];
}

function answeredRows(current: ReadonlyMap<string, Signup>, written: readonly Signup[]): Map<string, Signup> {
  const next = new Map(current);
  for (const signup of written) next.set(workRowKey(signup.slotId, signup.profileId), signup);
  return next;
}

function shownRows(rows: readonly Signup[], answered: ReadonlyMap<string, Signup>): Signup[] {
  return rows.map((signup) => {
    const written = answered.get(workRowKey(signup.slotId, signup.profileId));
    return written !== undefined && written.version >= signup.version ? written : signup;
  });
}

async function readCalendarData(
  client: ReturnType<typeof useApolloClient>,
  signup: Signup,
): Promise<NonNullable<GqlGetSignupCalendarDataQuery['showAndSellSignupCalendarData']>> {
  const { data, error } = await client.query<GqlGetSignupCalendarDataQuery>({
    query: GET_SIGNUP_CALENDAR_DATA,
    variables: { showAndSellId: signup.showAndSellId, slotId: signup.slotId, profileId: signup.profileId },
    fetchPolicy: 'network-only',
  });
  if (error) throw error;
  const invite = data?.showAndSellSignupCalendarData;
  if (!invite) throw new Error('The server answered no calendar data for this signup.');
  return invite;
}

const WorkSaveButton: React.FC<{ writable: boolean; loading: boolean; onSave: () => void }> = ({
  writable,
  loading,
  onSave,
}) => (
  <Button variant="contained" onClick={onSave} disabled={!writable || loading} data-testid="save-work">
    {loading ? 'Saving…' : 'Save worked time'}
  </Button>
);

const SavedCount: React.FC<{ count: number | null }> = ({ count }) => {
  if (count === null) return null;
  return (
    <Typography variant="body2" color="text.secondary" data-testid="work-saved-count">
      {count} work {count === 1 ? 'row' : 'rows'} saved.
    </Typography>
  );
};

const SignupTable: React.FC<{
  rows: Signup[];
  event: Event;
  names: Map<string, string>;
  drafts: Map<string, string>;
  writable: boolean;
  loading: boolean;
  onDraft: (key: string, value: string) => void;
  onDownload: (signup: Signup) => void;
}> = ({ rows, event, names, drafts, writable, loading, onDraft, onDownload }) => (
  <>
    <Table size="small" aria-label="Scout signups and confirmed work">
      <TableHead>
        <TableRow>
          <TableCell>Scout</TableCell>
          <TableCell>Slot</TableCell>
          <TableCell>Place</TableCell>
          <TableCell>Minutes worked</TableCell>
          <TableCell>Confirmed by</TableCell>
          <TableCell aria-label="Actions" />
        </TableRow>
      </TableHead>
      <TableBody>
        {rows.map((signup) => {
          const key = workRowKey(signup.slotId, signup.profileId);
          return (
            <SignupRow
              key={key}
              rowKey={key}
              signup={signup}
              slotName={slotNameOf(event.slots, signup.slotId)}
              scoutName={names.get(signup.profileId)}
              draft={drafts.get(key)}
              writable={writable}
              loading={loading}
              onDraft={onDraft}
              onDownload={onDownload}
            />
          );
        })}
      </TableBody>
    </Table>
  </>
);

const SignupRow: React.FC<{
  rowKey: string;
  signup: Signup;
  slotName: string;
  scoutName?: string;
  draft?: string;
  writable: boolean;
  loading: boolean;
  onDraft: (key: string, value: string) => void;
  onDownload: (signup: Signup) => void;
}> = ({ rowKey, signup, slotName, scoutName, draft, writable, loading, onDraft, onDownload }) => (
  <TableRow data-testid={`signup-row-${rowKey}`}>
    <TableCell data-testid={`signup-scout-${rowKey}`}>
      {scoutLabel({ profileId: signup.profileId, scoutName })}
    </TableCell>
    <TableCell data-testid={`signup-slot-${rowKey}`}>{slotName}</TableCell>
    <TableCell data-testid={`signup-status-${rowKey}`}>
      {signup.status === 'ACTIVE' ? 'Holding a place' : 'Cancelled'}
    </TableCell>
    <TableCell>
      <TextField
        size="small"
        inputMode="numeric"
        value={draft ?? String(signup.actualMinutes)}
        onChange={(input) => onDraft(rowKey, input.target.value)}
        disabled={!writable || loading}
        inputProps={{
          'data-testid': `work-minutes-${rowKey}`,
          'aria-label': `Minutes worked in slot ${slotName}`,
        }}
        sx={{ width: 96 }}
      />
    </TableCell>
    <TableCell data-testid={`signup-confirmed-by-${rowKey}`}>
      {signup.confirmedByAccountId ? 'Kernel' : 'Not confirmed'}
    </TableCell>
    <TableCell>
      <Button
        size="small"
        startIcon={<FileDownloadIcon />}
        onClick={() => onDownload(signup)}
        data-testid={`invite-${rowKey}`}
      >
        Calendar
      </Button>
    </TableCell>
  </TableRow>
);

const WorkPreviewCard: React.FC<{ preview: WorkPreview | null; timezone: string }> = ({ preview, timezone }) => {
  if (preview === null) return <WorkPreviewAbsent />;
  return (
    <Card variant="outlined" sx={{ mt: 3 }} data-testid="work-preview">
      <CardContent>
        <Typography variant="subtitle1" gutterBottom>
          Pending work picture (event version {preview.eventVersion})
        </Typography>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={3} flexWrap="wrap">
          <Typography data-testid="preview-minutes">{preview.totalConfirmedMinutes} confirmed minutes</Typography>
          <Typography data-testid="preview-rows">{preview.confirmedWorkRows} confirmed rows</Typography>
          <Typography data-testid="preview-people">{preview.confirmedParticipants} Scouts</Typography>
          <Typography data-testid="preview-actions">
            {preview.minimumFinalizationActions} finalization actions needed
          </Typography>
        </Stack>
        <Typography variant="body2" color="text.secondary" sx={{ pt: 1 }}>
          Computed against the event as it stands in {timezone}; a later change moves these numbers.
        </Typography>
      </CardContent>
    </Card>
  );
};

const WorkPreviewAbsent: React.FC = () => (
  <Card variant="outlined" sx={{ mt: 3 }} data-testid="work-preview-empty">
    <CardContent>
      <Typography color="text.secondary">
        The pending work picture appears after worked time is saved. It is computed, never approved — approving credit
        is what finalization does.
      </Typography>
    </CardContent>
  </Card>
);

/* eslint-disable react-refresh/only-export-components -- Helper functions exported for unit testing */
export {
  readCalendarData,
};
/* eslint-enable react-refresh/only-export-components */
