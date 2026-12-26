/**
 * JoinUnitCampaignPage - Join a Show & Sell unit campaign with its join code
 *
 * The page looks up the unit campaign by join code
 * (`UNIT_CAMPAIGN_JOIN_INFO`), shows what the caller would be joining
 * (unit, campaign, catalog, active status), then lets the caller link one
 * of their accessible Scout profiles — owned, or shared with WRITE access —
 * and one of that profile's campaigns (`JOIN_UNIT_CAMPAIGN`). Every join
 * carries an idempotency key so a retried request replays the original join
 * instead of creating a duplicate membership.
 *
 * A `?code=<joinCode>` URL parameter pre-fills the join code field and
 * auto-triggers the lookup on mount, so invite-style links land straight on
 * the campaign details.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useApolloClient, useLazyQuery, useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  CircularProgress,
  Container,
  FormControl,
  InputLabel,
  Link,
  MenuItem,
  Select,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { Check as CheckIcon } from '@mui/icons-material';
import { ErrorAlert } from '../components/ErrorAlert';
import { LoadingState } from '../components/LoadingState';
import { PageHeader } from '../components/PageHeader';
import { LIST_CAMPAIGNS_BY_PROFILE } from '../lib/graphql';
import { createIdempotencyKey } from '../lib/idempotency';
import { fetchAllMyProfiles, type MyProfile } from '../lib/myProfiles';
import { JOIN_UNIT_CAMPAIGN, UNIT_CAMPAIGN_JOIN_INFO } from '../lib/unitGraphql';
import type {
  GqlJoinUnitCampaignMutation,
  GqlListCampaignsByProfileQuery,
  GqlUnitCampaignJoinInfoQuery,
} from '../types/graphql-generated';

export type JoinInfo = NonNullable<GqlUnitCampaignJoinInfoQuery['unitCampaignJoinInfo']>;
export type CampaignOption = GqlListCampaignsByProfileQuery['listCampaignsByProfile']['campaigns'][number];

const NOT_FOUND_MESSAGE = "We couldn't find a unit campaign for that join code. Check the code and try again.";
const LOOKUP_FALLBACK_MESSAGE = 'Failed to look up the join code. Please try again.';
const JOIN_FALLBACK_MESSAGE = 'Failed to join the unit campaign. Please try again.';
const PROFILES_FALLBACK_MESSAGE = 'Failed to load your Scout profiles.';
const CAMPAIGNS_FALLBACK_MESSAGE = 'Failed to load campaigns for this profile.';
const INACTIVE_MESSAGE = 'This unit campaign is no longer active and cannot be joined.';
const NO_PROFILES_MESSAGE = "You don't have any Scout profiles with write access yet.";
const NO_CAMPAIGNS_MESSAGE = 'This profile has no campaigns yet.';

// ---------------------------------------------------------------------------
// Pure helpers (exported for unit tests)
// ---------------------------------------------------------------------------

/** Trims whitespace so a pasted code with stray spaces still resolves. */
const trimCode = (code: string): string => code.trim();

/** A code is empty when nothing remains after trimming. */
const isCodeEmpty = (code: string): boolean => trimCode(code) === '';

/** Extracts a display message from any thrown value, with a fallback. */
const getErrorMessage = (err: unknown, fallback: string): string => {
  if (!(err instanceof Error)) {
    return fallback;
  }
  return err.message || fallback;
};

/**
 * A profile is joinable when the caller owns it or was shared WRITE access —
 * read-only shares cannot be linked to a unit campaign.
 */
const canJoinWithProfile = (profile: MyProfile): boolean =>
  profile.isOwner === true || (profile.permissions ?? []).includes('WRITE');

/** Keeps only the profiles the caller may join a campaign with. */
const accessibleProfiles = (profiles: MyProfile[]): MyProfile[] => profiles.filter(canJoinWithProfile);

export interface LookupOutcome {
  info: JoinInfo | null;
  message: string;
}

/**
 * Maps a finished lookup (data, error, or neither) onto what the page shows:
 * the campaign details, or a clear not-found/error message.
 */
const resolveLookupOutcome = (data: GqlUnitCampaignJoinInfoQuery | undefined, error: unknown): LookupOutcome => {
  if (error) {
    return { info: null, message: getErrorMessage(error, LOOKUP_FALLBACK_MESSAGE) };
  }
  const info = data?.unitCampaignJoinInfo ?? null;
  if (info === null) {
    return { info: null, message: NOT_FOUND_MESSAGE };
  }
  return { info, message: '' };
};

/** The join button only makes sense against an active campaign. */
const hasActiveCampaign = (info: JoinInfo | null): boolean => info !== null && info.isActive;

/** Joining needs an active campaign plus one selected profile and campaign. */
const isSelectionReady = (info: JoinInfo | null, profileId: string, campaignId: string): boolean =>
  hasActiveCampaign(info) && profileId !== '' && campaignId !== '';

/** The join submit is gated on in-flight work and on a complete selection. */
const isJoinDisabled = (joining: boolean, lookupLoading: boolean, selectionReady: boolean): boolean =>
  joining || lookupLoading || !selectionReady;

/** The lookup button waits for idle state and a non-empty code. */
const isLookupDisabled = (lookupLoading: boolean, code: string): boolean => lookupLoading || isCodeEmpty(code);

/** "Pack 124 · Springfield, IL" — the unit's type, number, city, and state. */
const describeUnitLine = (info: JoinInfo): string => `${info.unitType} ${info.unitNumber} · ${info.city}, ${info.state}`;

/** Campaign name, year, and catalog (the catalog is optional on the server). */
const describeCampaignLine = (info: JoinInfo): string => {
  const name = `${info.campaignName} (${info.campaignYear})`;
  return info.catalogName ? `${name} · ${info.catalogName}` : name;
};

/** Active-status line for the info panel. */
const describeStatusLine = (info: JoinInfo): string => (info.isActive ? 'Status: Active' : 'Status: Inactive');

/** Lookup button label reflects the in-flight state. */
const getLookupButtonText = (lookupLoading: boolean): string => (lookupLoading ? 'Looking Up...' : 'Look Up');

/** Lookup button spinner while the query is in flight. */
const getLookupIcon = (lookupLoading: boolean) => (lookupLoading ? <CircularProgress size={20} /> : undefined);

/** Join button label reflects the in-flight state. */
const getJoinButtonText = (joining: boolean): string => (joining ? 'Joining...' : 'Join Campaign');

/** Join button spinner while the mutation is in flight. */
const getJoinIcon = (joining: boolean) => (joining ? <CircularProgress size={20} /> : undefined);

/** Pulls the campaign list out of a listCampaignsByProfile response. */
const extractCampaigns = (data: GqlListCampaignsByProfileQuery | null | undefined): CampaignOption[] =>
  data?.listCampaignsByProfile.campaigns ?? [];

/** Profile option label, flagged with the caller's relationship to it. */
const describeProfileOption = (profile: MyProfile): string =>
  `${profile.sellerName}${profile.isOwner === true ? ' (Owner)' : ' (Shared)'}`;

/** Campaign option label: name and year. */
const describeCampaignOption = (campaign: CampaignOption): string =>
  `${campaign.campaignName} (${campaign.campaignYear})`;

/** Success copy names the joined campaign when the server echoed it back. */
const buildJoinSuccessMessage = (campaignName?: string | null): string =>
  campaignName ? `Successfully joined ${campaignName}!` : 'Successfully joined the unit campaign!';

// ---------------------------------------------------------------------------
// Presentational sub-components (kept small so every function stays simple)
// ---------------------------------------------------------------------------

const ConditionalErrorAlert: React.FC<{ message: string }> = ({ message }) =>
  message ? <ErrorAlert message={message} /> : null;

const JoinCodeForm: React.FC<{
  code: string;
  onCodeChange: (code: string) => void;
  onLookup: () => void;
  lookupLoading: boolean;
  disabled: boolean;
}> = ({ code, onCodeChange, onLookup, lookupLoading, disabled }) => (
  <Stack spacing={2}>
    <TextField
      fullWidth
      label="Join Code"
      placeholder="Enter the join code your unit administrator shared"
      value={code}
      onChange={(e) => onCodeChange(e.target.value)}
      disabled={disabled}
      variant="outlined"
    />
    <Button
      fullWidth
      variant="contained"
      size="large"
      onClick={onLookup}
      disabled={isLookupDisabled(lookupLoading, code)}
      startIcon={getLookupIcon(lookupLoading)}
    >
      {getLookupButtonText(lookupLoading)}
    </Button>
  </Stack>
);

const UnitCampaignInfoPanel: React.FC<{ info: JoinInfo | null }> = ({ info }) => {
  if (!info) {
    return null;
  }
  return (
    <Stack spacing={1} sx={{ p: 2, bgcolor: 'action.hover', borderRadius: 1 }}>
      <Typography variant="h6">{info.unitDisplayName}</Typography>
      <Typography variant="body2" color="text.secondary">
        {describeUnitLine(info)}
      </Typography>
      <Typography variant="body2" color="text.secondary">
        {describeCampaignLine(info)}
      </Typography>
      <Typography variant="body2" color="text.secondary">
        {describeStatusLine(info)}
      </Typography>
      {!info.isActive && (
        <Alert severity="warning" sx={{ mt: 1 }}>
          {INACTIVE_MESSAGE}
        </Alert>
      )}
    </Stack>
  );
};

const ProfileSection: React.FC<{
  profiles: MyProfile[];
  loading: boolean;
  value: string;
  onChange: (profileId: string) => void;
  disabled: boolean;
}> = ({ profiles, loading, value, onChange, disabled }) => {
  if (loading) {
    return (
      <Stack spacing={1}>
        <Typography variant="h6">Select Profile</Typography>
        <LoadingState minHeight="80px" size={30} />
      </Stack>
    );
  }
  if (profiles.length === 0) {
    return (
      <Stack spacing={1}>
        <Typography variant="h6">Select Profile</Typography>
        <Typography color="text.secondary">{NO_PROFILES_MESSAGE}</Typography>
      </Stack>
    );
  }
  return (
    <FormControl fullWidth disabled={disabled}>
      <InputLabel id="join-profile-label">Scout Profile</InputLabel>
      <Select labelId="join-profile-label" value={value} label="Scout Profile" onChange={(e) => onChange(e.target.value)}>
        {profiles.map((profile) => (
          <MenuItem key={profile.profileId} value={profile.profileId}>
            {describeProfileOption(profile)}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
  );
};

const CampaignSection: React.FC<{
  campaigns: CampaignOption[];
  loading: boolean;
  value: string;
  onChange: (campaignId: string) => void;
  disabled: boolean;
}> = ({ campaigns, loading, value, onChange, disabled }) => {
  if (loading) {
    return (
      <Stack spacing={1}>
        <Typography variant="h6">Select Campaign</Typography>
        <LoadingState minHeight="80px" size={30} />
      </Stack>
    );
  }
  if (campaigns.length === 0) {
    return (
      <Stack spacing={1}>
        <Typography variant="h6">Select Campaign</Typography>
        <Typography color="text.secondary">{NO_CAMPAIGNS_MESSAGE}</Typography>
      </Stack>
    );
  }
  return (
    <FormControl fullWidth disabled={disabled}>
      <InputLabel id="join-campaign-label">Campaign</InputLabel>
      <Select labelId="join-campaign-label" value={value} label="Campaign" onChange={(e) => onChange(e.target.value)}>
        {campaigns.map((campaign) => (
          <MenuItem key={campaign.campaignId} value={campaign.campaignId}>
            {describeCampaignOption(campaign)}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
  );
};

const JoinSubmitButton: React.FC<{
  disabled: boolean;
  joining: boolean;
  onJoin: () => void;
}> = ({ disabled, joining, onJoin }) => (
  <Button
    fullWidth
    variant="contained"
    size="large"
    onClick={onJoin}
    disabled={disabled}
    startIcon={getJoinIcon(joining)}
  >
    {getJoinButtonText(joining)}
  </Button>
);

const JoinSuccessPanel: React.FC<{ message: string; onViewScouts: () => void }> = ({ message, onViewScouts }) => (
  <Alert severity="success" icon={<CheckIcon />}>
    <Stack spacing={1}>
      <Typography>{message}</Typography>
      <Link onClick={onViewScouts} underline="always">
        View My Scouts
      </Link>
    </Stack>
  </Alert>
);

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

export const JoinUnitCampaignPage: React.FC = () => {
  const navigate = useNavigate();
  const apolloClient = useApolloClient();
  const [searchParams] = useSearchParams();
  const initialCode = searchParams.get('code') ?? '';

  const [joinCode, setJoinCode] = useState(initialCode);
  const [joinInfo, setJoinInfo] = useState<JoinInfo | null>(null);
  const [lookupMessage, setLookupMessage] = useState('');
  const [profiles, setProfiles] = useState<MyProfile[]>([]);
  const [profilesLoading, setProfilesLoading] = useState(true);
  const [profilesMessage, setProfilesMessage] = useState('');
  const [selectedProfileId, setSelectedProfileId] = useState('');
  const [campaigns, setCampaigns] = useState<CampaignOption[]>([]);
  const [campaignsLoading, setCampaignsLoading] = useState(false);
  const [campaignsMessage, setCampaignsMessage] = useState('');
  const [selectedCampaignId, setSelectedCampaignId] = useState('');
  const [joinMessage, setJoinMessage] = useState('');
  const [joinError, setJoinError] = useState('');
  const autoLookupRef = useRef(false);

  const [lookupJoinInfo, { data: lookupData, error: lookupError, loading: lookupLoading }] =
    useLazyQuery<GqlUnitCampaignJoinInfoQuery>(UNIT_CAMPAIGN_JOIN_INFO);

  const handleJoinCompleted = (data: { joinUnitCampaign: { campaignName?: string | null } }) => {
    setJoinMessage(buildJoinSuccessMessage(data.joinUnitCampaign.campaignName));
    setJoinError('');
  };

  const handleJoinError = (err: Error) => {
    setJoinError(getErrorMessage(err, JOIN_FALLBACK_MESSAGE));
  };

  const [joinUnitCampaign, { loading: joining }] = useMutation<GqlJoinUnitCampaignMutation>(JOIN_UNIT_CAMPAIGN, {
    onCompleted: handleJoinCompleted,
    onError: handleJoinError,
  });

  const runLookup = useCallback((code: string) => {
    setJoinInfo(null);
    setLookupMessage('');
    void lookupJoinInfo({ variables: { joinCode: trimCode(code) } });
  }, [lookupJoinInfo]);

  // Auto-run the lookup once when the URL carries a join code (?code=...).
  useEffect(() => {
    const shouldAutoLookup = initialCode !== '' && !autoLookupRef.current;
    if (shouldAutoLookup) {
      autoLookupRef.current = true;
      void runLookup(initialCode);
    }
  }, [initialCode, runLookup]);

  // Apply each finished lookup (found, not found, or error) to the page state.
  useEffect(() => {
    if (!lookupData && !lookupError) {
      return;
    }
    const outcome = resolveLookupOutcome(lookupData, lookupError);
    setJoinInfo(outcome.info);
    setLookupMessage(outcome.message);
  }, [lookupData, lookupError]);

  const loadProfiles = useCallback(async () => {
    setProfilesLoading(true);
    setProfilesMessage('');
    try {
      setProfiles(accessibleProfiles(await fetchAllMyProfiles(apolloClient)));
    } catch (err) {
      setProfilesMessage(getErrorMessage(err, PROFILES_FALLBACK_MESSAGE));
    } finally {
      setProfilesLoading(false);
    }
  }, [apolloClient]);

  useEffect(() => {
    void loadProfiles();
  }, [loadProfiles]);

  const loadCampaigns = useCallback(async (profileId: string) => {
    setCampaigns([]);
    setCampaignsMessage('');
    setCampaignsLoading(true);
    try {
      const { data, error } = await apolloClient.query<GqlListCampaignsByProfileQuery>({
        query: LIST_CAMPAIGNS_BY_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      if (error) {
        throw error;
      }
      setCampaigns(extractCampaigns(data));
    } catch (err) {
      setCampaignsMessage(getErrorMessage(err, CAMPAIGNS_FALLBACK_MESSAGE));
    } finally {
      setCampaignsLoading(false);
    }
  }, [apolloClient]);

  // Loading campaigns for a profile whenever the selection changes.
  useEffect(() => {
    if (selectedProfileId !== '') {
      void loadCampaigns(selectedProfileId);
    }
  }, [selectedProfileId, loadCampaigns]);

  const handleProfileChange = (profileId: string) => {
    setSelectedProfileId(profileId);
    setSelectedCampaignId('');
  };

  const handleSubmit = async () => {
    setJoinError('');
    try {
      await joinUnitCampaign({
        variables: {
          input: {
            joinCode: trimCode(joinCode),
            profileId: selectedProfileId,
            campaignId: selectedCampaignId,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
    } catch {
      // The onError callback already surfaced the message; this catch only
      // keeps the rejected mutate promise from escaping the click handler.
    }
  };

  const selectionReady = isSelectionReady(joinInfo, selectedProfileId, selectedCampaignId);

  return (
    <Container maxWidth="sm" sx={{ py: 3 }}>
      <PageHeader title="Join a Unit Campaign" subtitle="Enter the join code your unit administrator shared" />
      <Stack spacing={3}>
        <ConditionalErrorAlert message={lookupMessage} />
        <ConditionalErrorAlert message={profilesMessage} />
        <ConditionalErrorAlert message={campaignsMessage} />
        <ConditionalErrorAlert message={joinError} />

        <JoinCodeForm
          code={joinCode}
          onCodeChange={setJoinCode}
          onLookup={() => {
            void runLookup(joinCode);
          }}
          lookupLoading={lookupLoading}
          disabled={joining}
        />

        <UnitCampaignInfoPanel info={joinInfo} />

        <ProfileSection
          profiles={profiles}
          loading={profilesLoading}
          value={selectedProfileId}
          onChange={handleProfileChange}
          disabled={joining}
        />

        <CampaignSection
          campaigns={campaigns}
          loading={campaignsLoading}
          value={selectedCampaignId}
          onChange={setSelectedCampaignId}
          disabled={joining || selectedProfileId === ''}
        />

        <JoinSubmitButton
          disabled={isJoinDisabled(joining, lookupLoading, selectionReady)}
          joining={joining}
          onJoin={() => {
            void handleSubmit();
          }}
        />

        {joinMessage && (
          <JoinSuccessPanel
            message={joinMessage}
            onViewScouts={() => {
              void navigate('/scouts');
            }}
          />
        )}
      </Stack>
    </Container>
  );
};

/* eslint-disable react-refresh/only-export-components -- Helper functions exported for unit testing */
export {
  trimCode,
  isCodeEmpty,
  getErrorMessage,
  canJoinWithProfile,
  accessibleProfiles,
  resolveLookupOutcome,
  hasActiveCampaign,
  isSelectionReady,
  isJoinDisabled,
  isLookupDisabled,
  describeUnitLine,
  describeCampaignLine,
  describeProfileOption,
  describeCampaignOption,
  describeStatusLine,
  getLookupButtonText,
  getLookupIcon,
  getJoinButtonText,
  getJoinIcon,
  extractCampaigns,
  buildJoinSuccessMessage,
};
/* eslint-enable react-refresh/only-export-components */
