/**
 * UnitCampaignJoinFlow - the shared unit-campaign join workflow.
 *
 * One implementation, two hosts: `/join` (JoinUnitCampaignPage) and the
 * Accept Invite page's Unit Campaign Invite mode (AcceptInvitePage). The flow
 * looks the unit campaign up by join code (`UNIT_CAMPAIGN_JOIN_INFO`), shows
 * what the caller would be joining, lets them link one of their accessible
 * Scout profiles (owned or WRITE-shared) and one of that profile's campaigns
 * (`JOIN_UNIT_CAMPAIGN`), and carries an idempotency key on every join so a
 * retried request replays the original join instead of duplicating the
 * membership.
 *
 * The no-compatible-campaign path: when the selected profile has no campaign
 * on the unit campaign's catalog — including the reported case of a profile
 * with no campaigns at all — the flow offers an obvious *Create Campaign*
 * action that creates the required seller campaign through the standard
 * `CREATE_CAMPAIGN` mutation (the same pipeline that enforces owner/WRITE
 * access and the latestCampaignId pointer), defaults its name and year to the
 * unit campaign's, locks its catalog to the unit campaign's catalog, and
 * selects it as soon as it exists. The server-side join invariants — active
 * check, catalog match, membership binding, idempotent replay — are untouched;
 * this only gives the user a path to satisfy them.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useApolloClient, useLazyQuery, useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  Link,
  MenuItem,
  Select,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { Add as AddIcon, Check as CheckIcon } from '@mui/icons-material';

import { ErrorAlert } from '../ErrorAlert';
import { LoadingState } from '../LoadingState';
import { CampaignYearField } from '../CampaignYearField';
import { CREATE_CAMPAIGN } from '../../lib/graphql';
import { createIdempotencyKey } from '../../lib/idempotency';
import { ensureCatalogId, ensureProfileId } from '../../lib/ids';
import {
  buildJoinSuccessMessage,
  CAMPAIGNS_FALLBACK_MESSAGE,
  describeCampaignLine,
  describeCampaignOption,
  describeProfileOption,
  describeStatusLine,
  describeUnitLine,
  fetchAllJoinableProfiles,
  fetchCampaignsForProfile,
  getErrorMessage,
  hasNoMatchingCampaigns,
  INACTIVE_MESSAGE,
  isCampaignCatalogMatch,
  isJoinDisabled,
  isJoinSelectionReady,
  isLookupDisabled,
  JOIN_FALLBACK_MESSAGE,
  needsSellerCampaignCreation,
  NO_CAMPAIGNS_MESSAGE,
  NO_PROFILES_MESSAGE,
  noMatchingCatalogMessage,
  PROFILES_FALLBACK_MESSAGE,
  resolveLookupOutcome,
  selectedCampaignMatchesCatalog,
  trimCode,
  validateCreateCampaignForm,
  CREATE_CAMPAIGN_REQUIRED_MESSAGE,
  defaultCreateCampaignName,
  defaultCreateCampaignYear,
} from '../../lib/unitCampaignJoin';
import { JOIN_UNIT_CAMPAIGN, UNIT_CAMPAIGN_JOIN_INFO } from '../../lib/unitGraphql';
import type {
  GqlCreateCampaignMutation,
  GqlJoinUnitCampaignMutation,
  GqlUnitCampaignJoinInfoQuery,
} from '../../types/graphql-generated';
import type { CampaignOption, JoinableProfile, JoinInfo } from '../../lib/unitCampaignJoin';

export interface UnitCampaignJoinFlowProps {
  /** Pre-filled join code (e.g. from `?code=`); a non-empty value auto-looks-up. */
  initialCode?: string;
}

const CREATE_CAMPAIGN_FALLBACK_MESSAGE = 'Failed to create the campaign. Please try again.';

/** Lookup button label reflects the in-flight state. */
const getLookupButtonText = (lookupLoading: boolean): string => (lookupLoading ? 'Looking Up...' : 'Look Up');

/** Lookup button spinner while the query is in flight. */
const getLookupIcon = (lookupLoading: boolean) => (lookupLoading ? <CircularProgress size={20} /> : undefined);

/** Join button label reflects the in-flight state. */
const getJoinButtonText = (joining: boolean): string => (joining ? 'Joining...' : 'Join Campaign');

/** Join button spinner while the mutation is in flight. */
const getJoinIcon = (joining: boolean) => (joining ? <CircularProgress size={20} /> : undefined);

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
  profiles: JoinableProfile[];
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
      <Select
        labelId="join-profile-label"
        value={value}
        label="Scout Profile"
        onChange={(e) => onChange(e.target.value)}
      >
        {profiles.map((profile) => (
          <MenuItem key={profile.profileId} value={profile.profileId}>
            {describeProfileOption(profile)}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
  );
};

const NoMatchingCatalogAlert: React.FC<{ campaigns: CampaignOption[]; joinInfo: JoinInfo | null }> = ({
  campaigns,
  joinInfo,
}) =>
  hasNoMatchingCampaigns(campaigns, joinInfo) ? (
    <Alert severity="info">{noMatchingCatalogMessage(joinInfo)}</Alert>
  ) : null;

/** The obvious path when the profile cannot join with an existing campaign. */
const CreateCampaignPrompt: React.FC<{ onOpen: () => void; disabled: boolean }> = ({ onOpen, disabled }) => (
  <Stack spacing={1} sx={{ p: 2, bgcolor: 'action.hover', borderRadius: 1 }}>
    <Typography variant="body2">{CREATE_CAMPAIGN_REQUIRED_MESSAGE}</Typography>
    <Button variant="contained" onClick={onOpen} disabled={disabled} startIcon={<AddIcon />}>
      Create Campaign
    </Button>
  </Stack>
);

const CampaignLoadingState: React.FC = () => (
  <Stack spacing={1}>
    <Typography variant="h6">Select Campaign</Typography>
    <LoadingState minHeight="80px" size={30} />
  </Stack>
);

const CampaignMessageState: React.FC<{ message: string }> = ({ message }) => (
  <Stack spacing={1}>
    <Typography variant="h6">Select Campaign</Typography>
    <Typography color="text.secondary">{message}</Typography>
  </Stack>
);

const CampaignSection: React.FC<{
  campaigns: CampaignOption[];
  joinInfo: JoinInfo | null;
  loading: boolean;
  hasError: boolean;
  value: string;
  onChange: (campaignId: string) => void;
  disabled: boolean;
  onOpenCreateDialog: () => void;
}> = ({ campaigns, joinInfo, loading, hasError, value, onChange, disabled, onOpenCreateDialog }) => {
  if (loading) {
    return <CampaignLoadingState />;
  }
  if (hasError) {
    return <CampaignMessageState message="Campaigns could not be loaded." />;
  }
  const needsCampaign = needsSellerCampaignCreation(campaigns, joinInfo);
  const createPrompt = needsCampaign ? <CreateCampaignPrompt onOpen={onOpenCreateDialog} disabled={disabled} /> : null;
  if (campaigns.length === 0) {
    return (
      <Stack spacing={1}>
        <Typography variant="h6">Select Campaign</Typography>
        <Typography color="text.secondary">{NO_CAMPAIGNS_MESSAGE}</Typography>
        {createPrompt}
      </Stack>
    );
  }
  return (
    <Stack spacing={1}>
      <NoMatchingCatalogAlert campaigns={campaigns} joinInfo={joinInfo} />
      {createPrompt}
      <CampaignSelect campaigns={campaigns} joinInfo={joinInfo} value={value} onChange={onChange} disabled={disabled} />
    </Stack>
  );
};

const CampaignSelect: React.FC<{
  campaigns: CampaignOption[];
  joinInfo: JoinInfo | null;
  value: string;
  onChange: (campaignId: string) => void;
  disabled: boolean;
}> = ({ campaigns, joinInfo, value, onChange, disabled }) => (
  <FormControl fullWidth disabled={disabled}>
    <InputLabel id="join-campaign-label">Campaign</InputLabel>
    <Select
      labelId="join-campaign-label"
      value={value}
      label="Campaign"
      onChange={(e) => onChange(e.target.value)}
    >
      {campaigns.map((campaign) => {
        const matches = isCampaignCatalogMatch(campaign, joinInfo);
        return (
          <MenuItem key={campaign.campaignId} value={campaign.campaignId} disabled={!matches}>
            {describeCampaignOption(campaign, matches)}
          </MenuItem>
        );
      })}
    </Select>
  </FormControl>
);

/**
 * Creates the seller campaign the join requires: name and year default to the
 * unit campaign's, and the catalog is locked to the unit campaign's catalog so
 * the new campaign matches by construction. The mutation runs the standard
 * createCampaign pipeline (owner/WRITE check, catalog id validation,
 * latestCampaignId stamping); failures surface inside the dialog.
 */
/** The locked-catalog caption: the unit campaign's catalog name, then its id. */
const lockedCatalogLabel = (joinInfo: JoinInfo | null): string =>
  joinInfo?.catalogName ?? joinInfo?.catalogId ?? 'the unit campaign catalog';

/** The create dialog's inline error, isolated to keep the dialog's complexity flat. */
const CreateFormError: React.FC<{ message: string | null; onClose: () => void }> = ({ message, onClose }) =>
  message ? (
    <Alert severity="error" onClose={onClose}>
      {message}
    </Alert>
  ) : null;

/** The create dialog's submit label, isolated to keep the dialog's complexity flat. */
const createCampaignLabel = (loading: boolean): string => (loading ? 'Creating...' : 'Create Campaign');

const CreateSellerCampaignDialog: React.FC<{
  open: boolean;
  joinInfo: JoinInfo | null;
  profileId: string;
  onClose: () => void;
  onCreated: (campaignId: string) => void;
}> = ({ open, joinInfo, profileId, onClose, onCreated }) => {
  const [campaignName, setCampaignName] = useState('');
  const [campaignYear, setCampaignYear] = useState(0);
  const [formError, setFormError] = useState<string | null>(null);

  // Reset the form (with the unit campaign's defaults) whenever it opens.
  useEffect(() => {
    if (open) {
      setCampaignName(defaultCreateCampaignName(joinInfo));
      setCampaignYear(defaultCreateCampaignYear(joinInfo, new Date().getFullYear()));
      setFormError(null);
    }
  }, [open, joinInfo]);

  const [createCampaign, { loading }] = useMutation<GqlCreateCampaignMutation>(CREATE_CAMPAIGN, {
    onCompleted: (data) => {
      onCreated(data.createCampaign.campaignId);
    },
  });

  const handleSubmit = async () => {
    const validationError = validateCreateCampaignForm(campaignName, campaignYear);
    if (validationError) {
      setFormError(validationError);
      return;
    }
    setFormError(null);
    try {
      await createCampaign({
        variables: {
          input: {
            profileId: ensureProfileId(profileId),
            campaignName: campaignName.trim(),
            campaignYear,
            catalogId: ensureCatalogId(joinInfo?.catalogId),
          },
        },
      });
    } catch (err) {
      setFormError(getErrorMessage(err, CREATE_CAMPAIGN_FALLBACK_MESSAGE));
    }
  };

  const catalogLabel = lockedCatalogLabel(joinInfo);

  return (
    <Dialog open={open} onClose={onClose} fullWidth>
      <DialogTitle>Create Campaign for Joining</DialogTitle>
      <DialogContent>
        <Stack spacing={2} sx={{ pt: 1 }}>
          <CreateFormError message={formError} onClose={() => setFormError(null)} />
          <Typography variant="body2" color="text.secondary">
            This profile has no campaign on the unit campaign's catalog. Create one here — it is selected
            automatically so you can join right away.
          </Typography>
          <TextField
            label="Campaign Name"
            value={campaignName}
            onChange={(event) => setCampaignName(event.target.value)}
            disabled={loading}
            required
            fullWidth
          />
          <CampaignYearField
            label="Campaign Year"
            value={campaignYear}
            onChange={setCampaignYear}
            disabled={loading}
          />
          <Stack spacing={0.5}>
            <Typography variant="caption" color="text.secondary">
              Catalog (locked to the unit campaign)
            </Typography>
            <Typography variant="body2" sx={{ fontFamily: 'monospace', wordBreak: 'break-all' }}>
              {catalogLabel}
            </Typography>
          </Stack>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={loading}>
          Cancel
        </Button>
        <Button onClick={() => { void handleSubmit(); }} variant="contained" disabled={loading}>
          {createCampaignLabel(loading)}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const JoinSubmitButton: React.FC<{ disabled: boolean; joining: boolean; onJoin: () => void }> = ({
  disabled,
  joining,
  onJoin,
}) => (
  <Button fullWidth variant="contained" size="large" onClick={onJoin} disabled={disabled} startIcon={getJoinIcon(joining)}>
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
// Main workflow component
// ---------------------------------------------------------------------------

export const UnitCampaignJoinFlow: React.FC<UnitCampaignJoinFlowProps> = ({ initialCode = '' }) => {
  const navigate = useNavigate();
  const apolloClient = useApolloClient();

  const [joinCode, setJoinCode] = useState(initialCode);
  const [verifiedCode, setVerifiedCode] = useState('');
  const [joinInfo, setJoinInfo] = useState<JoinInfo | null>(null);
  const [lookupMessage, setLookupMessage] = useState('');
  const [profiles, setProfiles] = useState<JoinableProfile[]>([]);
  const [profilesLoading, setProfilesLoading] = useState(true);
  const [profilesMessage, setProfilesMessage] = useState('');
  const [selectedProfileId, setSelectedProfileId] = useState('');
  const [campaigns, setCampaigns] = useState<CampaignOption[]>([]);
  const [campaignsLoading, setCampaignsLoading] = useState(false);
  const [campaignsMessage, setCampaignsMessage] = useState('');
  const [selectedCampaignId, setSelectedCampaignId] = useState('');
  const [joinMessage, setJoinMessage] = useState('');
  const [joinError, setJoinError] = useState('');
  const [createDialogOpen, setCreateDialogOpen] = useState(false);

  const lastInitialCodeRef = useRef<string | null>(null);
  const pendingLookupCodeRef = useRef('');
  const campaignsRequestIdRef = useRef(0);
  const joinIdempotencyKeyRef = useRef<string | null>(null);

  const rotateJoinIdempotencyKey = useCallback(() => {
    joinIdempotencyKeyRef.current = null;
  }, []);

  const getJoinIdempotencyKey = (): string => {
    joinIdempotencyKeyRef.current ??= createIdempotencyKey();
    return joinIdempotencyKeyRef.current;
  };

  const [lookupJoinInfo, { data: lookupData, error: lookupError, loading: lookupLoading }] =
    useLazyQuery<GqlUnitCampaignJoinInfoQuery>(UNIT_CAMPAIGN_JOIN_INFO);

  const handleJoinCompleted = (data: { joinUnitCampaign: { campaignName?: string | null } }) => {
    setJoinMessage(buildJoinSuccessMessage(joinInfo?.campaignName ?? data.joinUnitCampaign.campaignName));
    setJoinError('');
    rotateJoinIdempotencyKey();
  };

  const handleJoinError = (err: Error) => {
    setJoinError(getErrorMessage(err, JOIN_FALLBACK_MESSAGE));
  };

  const [joinUnitCampaign, { loading: joining }] = useMutation<GqlJoinUnitCampaignMutation>(JOIN_UNIT_CAMPAIGN, {
    onCompleted: handleJoinCompleted,
    onError: handleJoinError,
  });

  const runLookup = useCallback(
    (code: string) => {
      const normalized = trimCode(code);
      pendingLookupCodeRef.current = normalized;
      setJoinInfo(null);
      setVerifiedCode('');
      setLookupMessage('');
      rotateJoinIdempotencyKey();
      void lookupJoinInfo({ variables: { joinCode: normalized } });
    },
    [lookupJoinInfo, rotateJoinIdempotencyKey],
  );

  const resetLookupState = useCallback(() => {
    setJoinInfo(null);
    setVerifiedCode('');
    setLookupMessage('');
    rotateJoinIdempotencyKey();
  }, [rotateJoinIdempotencyKey]);

  // Sync the input and trigger a lookup whenever the initial code changes
  // (including mount), so invite-style links land straight on the campaign.
  useEffect(() => {
    if (initialCode === lastInitialCodeRef.current) {
      return;
    }
    lastInitialCodeRef.current = initialCode;
    setJoinCode(initialCode);
    if (initialCode !== '') {
      runLookup(initialCode);
      return;
    }
    resetLookupState();
  }, [initialCode, runLookup, resetLookupState]);

  // Apply each finished lookup (found, not found, or error) to the page state.
  useEffect(() => {
    if (lookupLoading || (!lookupData && !lookupError)) {
      return;
    }
    const outcome = resolveLookupOutcome(lookupData, lookupError);
    setJoinInfo(outcome.info);
    setVerifiedCode(outcome.info ? pendingLookupCodeRef.current : '');
    setLookupMessage(outcome.message);
  }, [lookupData, lookupError, lookupLoading]);

  const loadProfiles = useCallback(async () => {
    setProfilesLoading(true);
    setProfilesMessage('');
    try {
      setProfiles(await fetchAllJoinableProfiles(apolloClient));
    } catch (err) {
      setProfilesMessage(getErrorMessage(err, PROFILES_FALLBACK_MESSAGE));
    } finally {
      setProfilesLoading(false);
    }
  }, [apolloClient]);

  useEffect(() => {
    void loadProfiles();
  }, [loadProfiles]);

  const loadCampaigns = useCallback(
    async (profileId: string) => {
      const requestId = ++campaignsRequestIdRef.current;
      const isCurrent = () => requestId === campaignsRequestIdRef.current;
      setCampaigns([]);
      setCampaignsMessage('');
      setCampaignsLoading(true);
      try {
        const nextCampaigns = await fetchCampaignsForProfile(apolloClient, profileId);
        if (isCurrent()) {
          setCampaigns(nextCampaigns);
        }
      } catch (err) {
        if (isCurrent()) {
          setCampaignsMessage(getErrorMessage(err, CAMPAIGNS_FALLBACK_MESSAGE));
        }
      } finally {
        if (isCurrent()) {
          setCampaignsLoading(false);
        }
      }
    },
    [apolloClient],
  );

  // Loading campaigns for a profile whenever the selection changes.
  useEffect(() => {
    if (selectedProfileId !== '') {
      void loadCampaigns(selectedProfileId);
    }
  }, [selectedProfileId, loadCampaigns]);

  const handleCodeChange = (nextCode: string) => {
    setJoinCode(nextCode);
    setJoinInfo(null);
    setVerifiedCode('');
    setLookupMessage('');
    rotateJoinIdempotencyKey();
  };

  const handleProfileChange = (profileId: string) => {
    setSelectedProfileId(profileId);
    setSelectedCampaignId('');
    rotateJoinIdempotencyKey();
  };

  const handleCampaignChange = (campaignId: string) => {
    setSelectedCampaignId(campaignId);
    rotateJoinIdempotencyKey();
  };

  const openCreateDialog = () => {
    setCreateDialogOpen(true);
  };

  const closeCreateDialog = () => {
    setCreateDialogOpen(false);
  };

  /** A created campaign joins the list, is selected, and unlocks the join. */
  const handleCampaignCreated = (campaignId: string) => {
    setCreateDialogOpen(false);
    setSelectedCampaignId(campaignId);
    rotateJoinIdempotencyKey();
    void loadCampaigns(selectedProfileId);
  };

  const handleSubmit = async () => {
    if (!selectedCampaignMatchesCatalog(campaigns, selectedCampaignId, joinInfo)) {
      setJoinError('The selected campaign does not use the same catalog as this unit campaign.');
      return;
    }
    setJoinError('');
    try {
      await joinUnitCampaign({
        variables: {
          input: {
            joinCode: verifiedCode,
            profileId: ensureProfileId(selectedProfileId),
            campaignId: selectedCampaignId,
            idempotencyKey: getJoinIdempotencyKey(),
          },
        },
      });
    } catch {
      // The onError callback already surfaced the message; this catch only
      // keeps the rejected mutate promise from escaping the click handler.
    }
  };

  const selectionReady = isJoinSelectionReady(joinInfo, selectedProfileId, selectedCampaignId, verifiedCode, campaigns);

  return (
    <Stack spacing={3}>
      <ConditionalErrorAlert message={lookupMessage} />
      <ConditionalErrorAlert message={profilesMessage} />
      <ConditionalErrorAlert message={campaignsMessage} />
      <ConditionalErrorAlert message={joinError} />

      <JoinCodeForm
        code={joinCode}
        onCodeChange={handleCodeChange}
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
        joinInfo={joinInfo}
        loading={campaignsLoading}
        hasError={campaignsMessage !== ''}
        value={selectedCampaignId}
        onChange={handleCampaignChange}
        disabled={joining || selectedProfileId === ''}
        onOpenCreateDialog={openCreateDialog}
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

      <CreateSellerCampaignDialog
        open={createDialogOpen}
        joinInfo={joinInfo}
        profileId={selectedProfileId}
        onClose={closeCreateDialog}
        onCreated={handleCampaignCreated}
      />
    </Stack>
  );
};
