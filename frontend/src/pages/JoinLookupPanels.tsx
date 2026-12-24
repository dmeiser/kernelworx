import React from 'react';
import { Link } from 'react-router-dom';
import { Alert, Button, Card, CardContent, Chip, Stack, TextField, Typography } from '@mui/material';
import { ErrorAlert } from '../components/ErrorAlert';
import { scoutReportPath, scoutSignupsPath, unitCampaignStatusLabel } from '../lib/units';

import { joinedMessage } from './unitCampaignJoinModel';
import type { JoinPreview, JoinedNotice } from './unitCampaignJoinModel';

export const JoinLookupCard: React.FC<{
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

export const JoinPreviewCard: React.FC<{ preview: JoinPreview | null }> = ({ preview }) => {
  if (!preview) return null;
  return (
    <Card variant="outlined" sx={{ mb: 3 }} data-testid="join-preview">
      <CardContent>
        <Stack direction="row" spacing={2} alignItems="center" sx={{ mb: 1 }}>
          <Typography variant="h6">{preview.campaignName}</Typography>
          <Chip
            size="small"
            color={preview.isActive ? 'success' : 'default'}
            label={unitCampaignStatusLabel(preview.isActive)}
          />
        </Stack>
        <Typography color="text.secondary">
          {preview.unitDisplayName} · {preview.campaignYear} · {preview.catalogName}
        </Typography>
      </CardContent>
    </Card>
  );
};

export const JoinedNoticeAlert: React.FC<{ notice: JoinedNotice | null }> = ({ notice }) => {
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
  const signupsTo = scoutSignupsPath({ unitCampaignId: notice.unitCampaignId, profileId: notice.profileId || undefined });
  if (!signupsTo || notice.status !== 'ACTIVE') return null;
  return (
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={1}>
      <Button component={Link} to={signupsTo} variant="contained" size="small" data-testid="join-success-signups">
        View Show &amp; Sell signups
      </Button>
      <Button
        component={Link}
        to={scoutReportPath({ unitCampaignId: notice.unitCampaignId, profileId: notice.profileId || undefined })}
        variant="outlined"
        size="small"
        data-testid="join-success-report"
      >
        My Scout report
      </Button>
    </Stack>
  );
};
