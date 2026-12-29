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
 * this only gives the user a path to satisfy them. When matching campaigns do
 * already exist, the contained prompt steps aside for a secondary outlined
 * *Create New Campaign* action below the select, preserving the
 * create-after-bound option (a matching campaign may already be bound to
 * another unit campaign and refuse the join).
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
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
  isCodeEmpty,
  isJoinDisabled,
  isJoinSelectionReady,
  isLookupDisabled,
  JOIN_FALLBACK_MESSAGE,
  NO_CAMPAIGNS_MESSAGE,
  NO_PROFILES_MESSAGE,
  noMatchingCatalogMessage,
  PROFILES_FALLBACK_MESSAGE,
  resolveLookupOutcome,
  SELECT_PROFILE_FIRST_MESSAGE,
  selectedCampaignMatchesCatalog,
  campaignCreationOffer,
  mergeCreatedCampaigns,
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
import type { CampaignOption, JoinableProfile, JoinInfo, CampaignCreationOffer } from '../../lib/unitCampaignJoin';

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
        {/* Zero joinable profiles is a dead end without a way out: link to the
            Scout profiles page where one can be created. A real router link keeps
            it a keyboard-focusable link (FUNC-4). */}
        <Link component={RouterLink} to="/scouts" underline="always" sx={{ alignSelf: 'flex-start' }}>
          Go to My Scouts
        </Link>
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

/** The create action shown below the campaign select when matching campaigns
 * already exist: preserves the create-after-bound option (a matching campaign
 * may already be bound to another unit campaign and refuse the join) as a
 * secondary, outlined action instead of the contained primary prompt. */
const SecondaryCreateCampaignButton: React.FC<{ onOpen: () => void; disabled: boolean }> = ({
  onOpen,
  disabled,
}) => (
  <Button
    variant="outlined"
    onClick={onOpen}
    disabled={disabled}
    startIcon={<AddIcon />}
    sx={{ alignSelf: 'flex-start' }}
  >
    Create New Campaign
  </Button>
);

const CampaignLoadingState: React.FC = () => (
  <Stack spacing={1}>
    <Typography variant="h6">Select Campaign</Typography>
    <LoadingState minHeight="80px" size={30} />
  </Stack>
);

const CampaignMessageState: React.FC<{ message: string; onRetry?: () => void }> = ({ message, onRetry }) => (
  <Stack spacing={1}>
    <Typography variant="h6">Select Campaign</Typography>
    <Typography color="text.secondary">{message}</Typography>
    {onRetry && (
      <Button onClick={onRetry} variant="outlined" size="small" sx={{ alignSelf: 'flex-start' }}>
        Retry
      </Button>
    )}
  </Stack>
);

/** The campaign list body for a selected profile: the no-campaigns hint or the
 * catalog-matched select, plus the create affordance the current offer calls
 * for (contained primary prompt when creation is needed, secondary outlined
 * action below the select when matching campaigns already exist). */
const CampaignListBody: React.FC<{
  campaigns: CampaignOption[];
  joinInfo: JoinInfo | null;
  creationOffer: CampaignCreationOffer;
  value: string;
  onChange: (campaignId: string) => void;
  disabled: boolean;
  onOpenCreateDialog: () => void;
}> = ({ campaigns, joinInfo, creationOffer, value, onChange, disabled, onOpenCreateDialog }) => {
  const showPrimaryCreate = creationOffer === 'primary';
  if (campaigns.length === 0) {
    return (
      <Stack spacing={1}>
        <Typography variant="h6">Select Campaign</Typography>
        <Typography color="text.secondary">{NO_CAMPAIGNS_MESSAGE}</Typography>
        {showPrimaryCreate && <CreateCampaignPrompt onOpen={onOpenCreateDialog} disabled={disabled} />}
      </Stack>
    );
  }
  return (
    <Stack spacing={1}>
      <NoMatchingCatalogAlert campaigns={campaigns} joinInfo={joinInfo} />
      {showPrimaryCreate && <CreateCampaignPrompt onOpen={onOpenCreateDialog} disabled={disabled} />}
      <CampaignSelect campaigns={campaigns} joinInfo={joinInfo} value={value} onChange={onChange} disabled={disabled} />
      {creationOffer === 'secondary' && (
        <SecondaryCreateCampaignButton onOpen={onOpenCreateDialog} disabled={disabled} />
      )}
    </Stack>
  );
};

const CampaignSection: React.FC<{
  campaigns: CampaignOption[];
  joinInfo: JoinInfo | null;
  profileSelected: boolean;
  loading: boolean;
  hasError: boolean;
  value: string;
  onChange: (campaignId: string) => void;
  disabled: boolean;
  onOpenCreateDialog: () => void;
  onRetry: () => void;
}> = ({
  campaigns,
  joinInfo,
  profileSelected,
  loading,
  hasError,
  value,
  onChange,
  disabled,
  onOpenCreateDialog,
  onRetry,
}) => {
  if (loading) {
    return <CampaignLoadingState />;
  }
  if (hasError) {
    return <CampaignMessageState message="Campaigns could not be loaded." onRetry={onRetry} />;
  }
  // Before a profile is picked there is no profile whose campaigns could be
  // missing, so the neutral select-profile copy replaces "no campaigns yet".
  if (!profileSelected) {
    return <CampaignMessageState message={SELECT_PROFILE_FIRST_MESSAGE} />;
  }
  return (
    <CampaignListBody
      campaigns={campaigns}
      joinInfo={joinInfo}
      creationOffer={campaignCreationOffer(profileSelected, campaigns, joinInfo)}
      value={value}
      onChange={onChange}
      disabled={disabled}
      onOpenCreateDialog={onOpenCreateDialog}
    />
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
  onCreated: (campaign: CampaignOption) => void;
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
      // Hand the whole created campaign back so the caller can merge and select
      // it immediately instead of refetching and hoping (ARCH-1).
      onCreated(data.createCampaign);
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

const JoinSuccessPanel: React.FC<{ message: string }> = ({ message }) => (
  <Alert severity="success" icon={<CheckIcon />}>
    <Stack spacing={1}>
      <Typography>{message}</Typography>
      {/* A real router link keeps the way out keyboard-focusable (FUNC-4). */}
      <Link component={RouterLink} to="/scouts" underline="always">
        View My Scouts
      </Link>
    </Stack>
  </Alert>
);

// ---------------------------------------------------------------------------
// Main workflow component
// ---------------------------------------------------------------------------

export const UnitCampaignJoinFlow: React.FC<UnitCampaignJoinFlowProps> = ({ initialCode = '' }) => {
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
  // Set once the current selection has joined successfully: the Join button stays
  // disabled for that selection so a second click cannot mint a fresh
  // idempotency key and pair a conflict with the lingering success alert.
  const [joinCompleted, setJoinCompleted] = useState(false);
  const [createDialogOpen, setCreateDialogOpen] = useState(false);

  const lastInitialCodeRef = useRef<string | null>(null);
  const pendingLookupCodeRef = useRef('');
  const campaignsRequestIdRef = useRef(0);
  const joinIdempotencyKeyRef = useRef<string | null>(null);
  // Campaigns created in this session for the currently selected profile. The
  // listCampaignsByProfile query can lag the write (eventual consistency), so a
  // background refresh unions these back in instead of dropping them; the set
  // is cleared whenever the profile selection changes, so a deliberate switch
  // can never revive another profile's campaigns.
  const createdCampaignsRef = useRef<CampaignOption[]>([]);

  const rotateJoinIdempotencyKey = useCallback(() => {
    joinIdempotencyKeyRef.current = null;
  }, []);

  const getJoinIdempotencyKey = (): string => {
    joinIdempotencyKeyRef.current ??= createIdempotencyKey();
    return joinIdempotencyKeyRef.current;
  };

  const [lookupJoinInfo, { data: lookupData, error: lookupError, loading: lookupLoading }] =
    useLazyQuery<GqlUnitCampaignJoinInfoQuery>(UNIT_CAMPAIGN_JOIN_INFO);

  // Clears the join outcome (success/error/done) so a stale result from a prior
  // selection can never linger across a code, lookup, profile, or campaign change.
  const clearJoinOutcome = useCallback(() => {
    setJoinMessage('');
    setJoinError('');
    setJoinCompleted(false);
  }, []);

  const handleJoinCompleted = (data: { joinUnitCampaign: { campaignName?: string | null } }) => {
    setJoinMessage(buildJoinSuccessMessage(joinInfo?.campaignName ?? data.joinUnitCampaign.campaignName));
    setJoinError('');
    setJoinCompleted(true);
    rotateJoinIdempotencyKey();
  };

  const handleJoinError = (err: Error) => {
    setJoinError(getErrorMessage(err, JOIN_FALLBACK_MESSAGE));
    // A failure replaces any prior success so the two alerts never stack.
    setJoinMessage('');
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
      clearJoinOutcome();
      rotateJoinIdempotencyKey();
      void lookupJoinInfo({ variables: { joinCode: normalized } });
    },
    [lookupJoinInfo, rotateJoinIdempotencyKey, clearJoinOutcome],
  );

  const resetLookupState = useCallback(() => {
    setJoinInfo(null);
    setVerifiedCode('');
    setLookupMessage('');
    clearJoinOutcome();
    rotateJoinIdempotencyKey();
  }, [rotateJoinIdempotencyKey, clearJoinOutcome]);

  // Sync the input and trigger a lookup whenever the initial code changes
  // (including mount), so invite-style links land straight on the campaign. A
  // whitespace-only code is treated as empty so it never fires a pointless lookup.
  useEffect(() => {
    if (initialCode === lastInitialCodeRef.current) {
      return;
    }
    lastInitialCodeRef.current = initialCode;
    setJoinCode(initialCode);
    if (!isCodeEmpty(initialCode)) {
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

  // Non-destructive background refresh after a campaign is created: replaces the
  // list on success — union-preserving any session-created campaign the lagging
  // list query has not projected yet — and leaves the already-merged list intact
  // on failure, so a transient fetch error can never wipe the campaign the user
  // just made (ARCH-1).
  const refreshCampaigns = useCallback(
    async (profileId: string) => {
      const requestId = ++campaignsRequestIdRef.current;
      try {
        const nextCampaigns = await fetchCampaignsForProfile(apolloClient, profileId);
        if (requestId === campaignsRequestIdRef.current) {
          setCampaigns(mergeCreatedCampaigns(nextCampaigns, createdCampaignsRef.current));
        }
      } catch {
        // Keep the merged list; the created campaign is already selected.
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
    clearJoinOutcome();
    rotateJoinIdempotencyKey();
  };

  const handleProfileChange = (profileId: string) => {
    setSelectedProfileId(profileId);
    setSelectedCampaignId('');
    // A deliberate profile switch resets the session-created set so a lagging
    // refresh can never revive the previous profile's campaigns here.
    createdCampaignsRef.current = [];
    clearJoinOutcome();
    rotateJoinIdempotencyKey();
  };

  const handleCampaignChange = (campaignId: string) => {
    setSelectedCampaignId(campaignId);
    clearJoinOutcome();
    rotateJoinIdempotencyKey();
  };

  const openCreateDialog = () => {
    setCreateDialogOpen(true);
  };

  const closeCreateDialog = () => {
    setCreateDialogOpen(false);
  };

  /** A created campaign is merged into the list and selected immediately, then a
   * non-destructive background refresh syncs the rest (ARCH-1). The creation is
   * also a join transition: a stale success (which would keep Join disabled for
   * the OLD selection) or a stale error (e.g. a CONFLICT on a campaign bound to
   * another unit) must not linger across the newly created campaign. */
  const handleCampaignCreated = (campaign: CampaignOption) => {
    setCreateDialogOpen(false);
    clearJoinOutcome();
    createdCampaignsRef.current = mergeCreatedCampaigns(createdCampaignsRef.current, [campaign]);
    setCampaigns((prev) => mergeCreatedCampaigns(prev, [campaign]));
    setSelectedCampaignId(campaign.campaignId);
    rotateJoinIdempotencyKey();
    void refreshCampaigns(selectedProfileId);
  };

  const handleSubmit = async () => {
    // Defensive backstop: the Join button is already disabled whenever the
    // selection is not catalog-ready, so this branch is not reachable through the
    // UI. Real join failures clear any stale success in handleJoinError instead.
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

  // Retry the primary campaign load (the error state's only way out); a created
  // campaign uses the non-destructive refresh instead.
  const retryLoadCampaigns = () => {
    if (selectedProfileId !== '') {
      void loadCampaigns(selectedProfileId);
    }
  };

  // Join stays disabled once the current selection has succeeded, so a second
  // click cannot mint a fresh idempotency key and stack a conflict on success.
  const joinDisabled = isJoinDisabled(joining, lookupLoading, selectionReady) || joinCompleted;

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
        profileSelected={selectedProfileId !== ''}
        loading={campaignsLoading}
        hasError={campaignsMessage !== ''}
        value={selectedCampaignId}
        onChange={handleCampaignChange}
        disabled={joining || selectedProfileId === ''}
        onOpenCreateDialog={openCreateDialog}
        onRetry={retryLoadCampaigns}
      />

      <JoinSubmitButton
        disabled={joinDisabled}
        joining={joining}
        onJoin={() => {
          void handleSubmit();
        }}
      />

      {joinMessage && <JoinSuccessPanel message={joinMessage} />}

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
