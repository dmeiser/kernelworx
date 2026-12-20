import React, { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useLazyQuery, useMutation, useQuery } from '@apollo/client/react';
import { Alert, Box, Button, Card, CardContent, Chip, Stack, TextField, Typography } from '@mui/material';
import HowToRegIcon from '@mui/icons-material/HowToReg';
import { GET_UNIT_CAMPAIGN_JOIN_INFO, JOIN_UNIT_CAMPAIGN, LIST_MY_PROFILES, LIST_MY_SHARES } from '../lib/graphql';
import { JoinProfilePicker } from '../components/JoinProfilePicker';
import { ErrorAlert, ErrorNote } from '../components/ErrorAlert';
import { PageHeader } from '../components/PageHeader';
import { createWriteIntent, joinableProfiles, refreshQuery, SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlGetUnitCampaignJoinInfoQuery,
  GqlListMyProfilesQuery,
  GqlListMySharesQuery,
} from '../types/graphql-generated';

interface JoinedNotice {
  campaignName: string;
  status: string;
  unitCampaignId: string;
  profileId: string;
}

type JoinPreview = NonNullable<GqlGetUnitCampaignJoinInfoQuery['unitCampaignJoinInfo']>;
type ScoutProfile = GqlListMyProfilesQuery['listMyProfiles']['profiles'][number];

function readPreview(data: GqlGetUnitCampaignJoinInfoQuery | undefined): JoinPreview | null {
  return data?.unitCampaignJoinInfo ?? null;
}

function readProfiles(data: GqlListMyProfilesQuery | undefined): ScoutProfile[] {
  return data?.listMyProfiles.profiles ?? [];
}

function readLookupError(error: unknown): string | null {
  if (!error) return null;
  return (error as Error).message || 'That code does not match an open campaign.';
}

export const UnitCampaignJoinPage: React.FC = () => {
  const [code, setCode] = useState('');
  const [lookedUpCode, setLookedUpCode] = useState('');
  const [localMessage, setLocalMessage] = useState<string | null>(null);
  const [joined, setJoined] = useState<JoinedNotice | null>(null);

  const [lookupJoinInfo, lookup] = useLazyQuery<GqlGetUnitCampaignJoinInfoQuery>(GET_UNIT_CAMPAIGN_JOIN_INFO);
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, { variables: { limit: 100 } });
  const shares = useQuery<GqlListMySharesQuery>(LIST_MY_SHARES);
  const preview = readPreview(lookup.data);

  const handleLookup = () => {
    const joinCode = code.trim();
    if (!joinCode) {
      setLocalMessage('Enter the join code your Unit admin gave you.');
      return;
    }
    setLocalMessage(null);
    setJoined(null);
    setLookedUpCode(joinCode);
    void lookupJoinInfo({ variables: { joinCode } });
  };

  return (
    <>
      <PageHeader
        title="Join a Unit Campaign"
        subtitle="Your Unit admin runs a campaign under a join code. Enter it here with the Scout profile to enrol."
        icon={HowToRegIcon}
      />

      <JoinLookupCard
        code={code}
        onCodeChange={setCode}
        onLookup={handleLookup}
        loading={lookup.loading}
        localMessage={localMessage}
        serverError={readLookupError(lookup.error)}
      />

      <JoinPreviewCard preview={preview} />
      <JoinProfileCard
        preview={preview}
        joined={joined}
        profiles={joinableProfiles(readProfiles(profiles.data), shares.data?.listMyShares)}
        joinCode={lookedUpCode}
        onJoined={setJoined}
        onProfileUsed={() => Promise.all([profiles.refetch(), shares.refetch()])}
      />
      <JoinedNoticeAlert notice={joined} />
    </>
  );
};

const JoinLookupCard: React.FC<{
  code: string;
  onCodeChange: (code: string) => void;
  onLookup: () => void;
  loading: boolean;
  localMessage: string | null;
  serverError: string | null;
}> = ({ code, onCodeChange, onLookup, loading, localMessage, serverError }) => (
  <Card variant="outlined" sx={{ mb: 3 }}>
    <CardContent>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1}>
        <TextField
          label="Join code"
          value={code}
          onChange={(event) => onCodeChange(event.target.value)}
          sx={{ flexGrow: 1 }}
          inputProps={{ 'data-testid': 'join-code-input' }}
        />
        <Button variant="contained" onClick={onLookup} disabled={loading} data-testid="lookup-join-code">
          {loading ? 'Checking…' : 'Check code'}
        </Button>
      </Stack>
      <JoinLookupMessages localMessage={localMessage} serverError={serverError} />
    </CardContent>
  </Card>
);

const JoinLookupMessages: React.FC<{ localMessage: string | null; serverError: string | null }> = ({
  localMessage,
  serverError,
}) => {
  if (localMessage) return <ErrorAlert sx={{ mt: 2 }} message={localMessage} />;
  if (serverError) return <ErrorAlert sx={{ mt: 2 }} message={serverError} />;
  return null;
};

const JoinPreviewCard: React.FC<{ preview: JoinPreview | null }> = ({ preview }) => {
  if (!preview) return null;
  return (
    <Card variant="outlined" sx={{ mb: 3 }} data-testid="join-preview">
      <CardContent>
        <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 1 }}>
          <Typography variant="h6">{preview.campaignName}</Typography>
          <Chip size="small" color="success" label="Open" />
        </Stack>
        <Typography color="text.secondary">
          {preview.unitDisplayName} · {preview.campaignYear} · {preview.catalogName}
        </Typography>
      </CardContent>
    </Card>
  );
};

const JoinProfileCard: React.FC<{
  preview: JoinPreview | null;
  joined: JoinedNotice | null;
  profiles: ScoutProfile[];
  joinCode: string;
  onJoined: (notice: JoinedNotice) => void;
  onProfileUsed: () => Promise<unknown>;
}> = ({ preview, joined, profiles, joinCode, onJoined, onProfileUsed }) => {
  const [profileId, setProfileId] = useState('');
  const [error, setError] = useState<string | null>(null);
  const intent = useRef(createWriteIntent());
  const [joinCampaign, { loading }] = useMutation(JOIN_UNIT_CAMPAIGN);

  if (!preview || joined) return null;

  const join = async () => {
    const campaignId = campaignIdForProfile(profiles, profileId);
    if (!campaignId) {
      setError('Choose a Scout profile that already has a campaign.');
      return;
    }
    setError(null);
    try {
      const idempotencyKey = intent.current.keyFor({ joinCode, campaignId });
      const result = await joinCampaign({
        variables: { input: { joinCode, campaignId, idempotency: { idempotencyKey } } },
      });
      intent.current.reset();
      onJoined({ campaignName: preview.campaignName, ...readMembership(result) });
      await refreshQuery(onProfileUsed);
    } catch (mutationError) {
      setError((mutationError as Error).message || 'You could not join this campaign.');
    }
  };

  return (
    <Card variant="outlined">
      <CardContent>
        <Typography variant="h6" gutterBottom>
          Which Scout profile is joining?
        </Typography>
        <Stack spacing={2}>
          <JoinProfilePicker profiles={profiles} value={profileId} onChange={setProfileId} disabled={loading} />
          <ErrorNote message={error} />
          <Box>
            <JoinSubmit loading={loading} disabled={!profileId} onJoin={join} />
          </Box>
        </Stack>
      </CardContent>
    </Card>
  );
};

const JoinSubmit: React.FC<{ loading: boolean; disabled: boolean; onJoin: () => Promise<void> }> = ({
  loading,
  disabled,
  onJoin,
}) => (
  <Button variant="contained" onClick={() => void onJoin()} disabled={loading || disabled} data-testid="submit-join">
    {loading ? 'Joining…' : 'Join campaign'}
  </Button>
);

const JoinedNoticeAlert: React.FC<{ notice: JoinedNotice | null }> = ({ notice }) => {
  if (!notice) return null;
  return (
    <Alert severity="success" data-testid="join-success">
      <Stack spacing={1.5}>
        <Typography>{joinedMessage(notice)}</Typography>
        <JoinedNoticeLinks notice={notice} />
      </Stack>
    </Alert>
  );
};

const JoinedNoticeLinks: React.FC<{ notice: JoinedNotice }> = ({ notice }) => {
  if (!notice.unitCampaignId) return null;
  const base = `${SHOW_SELL_BASE}/campaigns/${encodeURIComponent(notice.unitCampaignId)}`;
  const reportPath = notice.profileId
    ? `${base}/scout-report/${encodeURIComponent(notice.profileId)}`
    : `${base}/scout-report`;
  return (
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1}>
      <Button
        component={Link}
        to={`${base}/opportunities`}
        variant="contained"
        size="small"
        data-testid="join-success-signups"
      >
        View Show &amp; Sell signups
      </Button>
      <Button component={Link} to={reportPath} variant="outlined" size="small" data-testid="join-success-report">
        My Scout report
      </Button>
    </Stack>
  );
};

function joinedMessage(notice: JoinedNotice): string {
  if (notice.status === 'ACTIVE') return `Joined ${notice.campaignName}. Your Unit admin can now add you to events.`;
  return `Your membership in ${notice.campaignName} is ${notice.status}.`;
}

function campaignIdForProfile(profiles: ScoutProfile[], profileId: string): string | undefined {
  return profiles.find((profile) => profile.profileId === profileId)?.latestCampaign?.campaignId;
}

interface RawMembership {
  status?: string;
  unitCampaignId?: string;
  profileId?: string;
}

function unwrapMembership(result: unknown): RawMembership | undefined {
  return (result as { data?: { joinUnitCampaign?: RawMembership } } | undefined)?.data?.joinUnitCampaign;
}

function readMembership(result: unknown): { status: string; unitCampaignId: string; profileId: string } {
  const membership = unwrapMembership(result);
  if (!membership) return { status: 'ACTIVE', unitCampaignId: '', profileId: '' };
  return {
    status: membership.status ?? 'ACTIVE',
    unitCampaignId: membership.unitCampaignId ?? '',
    profileId: membership.profileId ?? '',
  };
}
