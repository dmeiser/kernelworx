/**
 * UnitCampaignJoinFlow - the shared unit-campaign join workflow.
 *
 * One implementation, two hosts: `/join` (JoinUnitCampaignPage) and the
 * Accept Invite page's Unit Campaign Invite mode (AcceptInvitePage). The flow
 * looks the unit campaign up by join code (`UNIT_CAMPAIGN_JOIN_INFO`), shows
 * what the caller would be joining, lets them pick one of their accessible
 * Scout profiles (owned or WRITE-shared), and activates ONE Join Campaign
 * action (`JOIN_UNIT_CAMPAIGN` with an idempotency key, never a campaignId).
 *
 * The seller campaign is the server's business: `joinUnitCampaign` without a
 * campaignId provisions or selects the profile's campaign deterministically
 * (its oldest active campaign on the unit campaign's catalog whose membership
 * guard is free, else a fresh campaign named after the unit campaign's), so
 * the joiner never sees a seller-campaign picker, a create-campaign dialog, or
 * any campaign-management vocabulary. A repeat join is refused by the server
 * ("already a member") instead of duplicating, and a retried request replays
 * the original join through its idempotency key.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link as RouterLink } from 'react-router-dom';
import { useApolloClient, useLazyQuery, useMutation } from '@apollo/client/react';
import {
  Alert,
  Button,
  CircularProgress,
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

import { ErrorAlert } from '../ErrorAlert';
import { LoadingState } from '../LoadingState';
import { createIdempotencyKey } from '../../lib/idempotency';
import { ensureProfileId } from '../../lib/ids';
import {
  buildJoinSuccessMessage,
  describeProfileOption,
  describeStatusLine,
  describeUnitLine,
  describeCampaignLine,
  fetchAllJoinableProfiles,
  getErrorMessage,
  INACTIVE_MESSAGE,
  isCodeEmpty,
  isJoinDisabled,
  isJoinSelectionReady,
  isLookupDisabled,
  JOIN_FALLBACK_MESSAGE,
  NO_PROFILES_MESSAGE,
  PROFILES_FALLBACK_MESSAGE,
  resolveLookupOutcome,
  trimCode,
} from '../../lib/unitCampaignJoin';
import { JOIN_UNIT_CAMPAIGN, UNIT_CAMPAIGN_JOIN_INFO } from '../../lib/unitGraphql';
import { grantShowAndSellAccessInCache } from '../../hooks/useShowAndSellAccess';
import type { GqlJoinUnitCampaignMutation, GqlUnitCampaignJoinInfoQuery } from '../../types/graphql-generated';
import type { JoinInfo, JoinableProfile } from '../../lib/unitCampaignJoin';

export interface UnitCampaignJoinFlowProps {
  /** Pre-filled join code (e.g. from `?code=`); a non-empty value auto-looks-up. */
  initialCode?: string;
}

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
  const [joinMessage, setJoinMessage] = useState('');
  const [joinError, setJoinError] = useState('');
  // Set once the current selection has joined successfully: the Join button stays
  // disabled for that selection so a second click cannot mint a fresh
  // idempotency key and pair a conflict with the lingering success alert.
  const [joinCompleted, setJoinCompleted] = useState(false);

  const lastInitialCodeRef = useRef<string | null>(null);
  const pendingLookupCodeRef = useRef('');
  const joinIdempotencyKeyRef = useRef<string | null>(null);
  // Monotonic lookup id: only the latest lookup's completion may write state.
  const lookupRequestIdRef = useRef(0);

  const rotateJoinIdempotencyKey = useCallback(() => {
    joinIdempotencyKeyRef.current = null;
  }, []);

  const getJoinIdempotencyKey = (): string => {
    joinIdempotencyKeyRef.current ??= createIdempotencyKey();
    return joinIdempotencyKeyRef.current;
  };

  // Active lookup loading state: tracked locally instead of binding to
  // useLazyQuery's raw `loading` flag so editing/resetting the code unlocks
  // Look Up immediately even while a superseded request is still settling.
  const [lookupLoading, setLookupLoading] = useState(false);

  const [lookupJoinInfo] = useLazyQuery<GqlUnitCampaignJoinInfoQuery>(UNIT_CAMPAIGN_JOIN_INFO, {
    // Always hit the network: a join code may have been revoked, or the
    // campaign activated/deactivated, since a prior lookup was cached.
    fetchPolicy: 'network-only',
  });

  // Clears the join outcome (success/error/done) so a stale result from a prior
  // selection can never linger across a code, lookup, or profile change.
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
    // The join mutated server-side membership: drop the cached list fields so
    // the next read refetches instead of showing a stale pre-join snapshot.
    apolloClient.cache.evict({ fieldName: 'listCampaignsByProfile' });
    apolloClient.cache.evict({ fieldName: 'listMyProfiles' });
    apolloClient.cache.gc();
  };

  const handleJoinError = (err: Error) => {
    // The server's message is the one-click flow's full vocabulary here: a
    // refused repeat join ("already a member"), a deactivated campaign, or a
    // revoked share all arrive as typed CONFLICT/NOT_FOUND/FORBIDDEN text.
    setJoinError(getErrorMessage(err, JOIN_FALLBACK_MESSAGE));
    // A failure replaces any prior success so the two alerts never stack.
    setJoinMessage('');
  };

  const [joinUnitCampaign, { loading: joining }] = useMutation<GqlJoinUnitCampaignMutation>(JOIN_UNIT_CAMPAIGN, {
    // Joining a scout campaign grants Show & Sells access: stamp the sidebar's
    // access gate directly in the cache instead of refetching
    // `MyShowAndSellAccess`. A refetch races the DynamoDB GSI behind the query
    // and can briefly re-read the pre-join row, overwriting the fresh `true`
    // with a stale `false`; the stamp is immune to that lag. Only an ACTIVE
    // membership counts toward the eligibility gate.
    update: (cache, result) => {
      if (result.data?.joinUnitCampaign?.status === 'ACTIVE') {
        grantShowAndSellAccessInCache(cache, { hasJoinedScoutCampaign: true });
      }
    },
    onCompleted: handleJoinCompleted,
    onError: handleJoinError,
  });

  // Apply a finished lookup (found, not found, or error) to the page state.
  const applyLookupOutcome = useCallback((data: GqlUnitCampaignJoinInfoQuery | undefined, error: unknown) => {
    const outcome = resolveLookupOutcome(data, error);
    setJoinInfo(outcome.info);
    setVerifiedCode(outcome.info ? pendingLookupCodeRef.current : '');
    setLookupMessage(outcome.message);
  }, []);

  const runLookup = useCallback(
    (code: string) => {
      const normalized = trimCode(code);
      pendingLookupCodeRef.current = normalized;
      // A lookup that completes after a newer one started — or after the code
      // was edited — is stale and must not overwrite the page.
      const requestId = ++lookupRequestIdRef.current;
      setLookupLoading(true);
      setJoinInfo(null);
      setVerifiedCode('');
      setLookupMessage('');
      clearJoinOutcome();
      rotateJoinIdempotencyKey();
      // Under production apolloClient (`errorPolicy: 'all'`), lookupJoinInfo
      // resolves `{ data, error }` rather than rejecting on GraphQL/network
      // errors, so `result.error` must be forwarded here; `.catch(...)` stays
      // as defense-in-depth for `errorPolicy: 'none'` or unexpected throws.
      void lookupJoinInfo({ variables: { joinCode: normalized } })
        .then((result) => {
          if (requestId !== lookupRequestIdRef.current) {
            return;
          }
          setLookupLoading(false);
          applyLookupOutcome(result.data, result.error);
        })
        .catch((err: unknown) => {
          if (requestId !== lookupRequestIdRef.current) {
            return;
          }
          setLookupLoading(false);
          applyLookupOutcome(undefined, err);
        });
    },
    [lookupJoinInfo, rotateJoinIdempotencyKey, clearJoinOutcome, applyLookupOutcome],
  );

  const resetLookupState = useCallback(() => {
    // Invalidate any in-flight lookup: its completion is now stale and Look Up
    // must be usable immediately for the next code.
    lookupRequestIdRef.current += 1;
    setLookupLoading(false);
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

  const handleCodeChange = (nextCode: string) => {
    // Editing the code invalidates any in-flight lookup and immediately unlocks Look Up.
    setJoinCode(nextCode);
    resetLookupState();
  };

  const handleProfileChange = (profileId: string) => {
    setSelectedProfileId(profileId);
    clearJoinOutcome();
    rotateJoinIdempotencyKey();
  };

  const handleSubmit = async () => {
    setJoinError('');
    try {
      await joinUnitCampaign({
        variables: {
          input: {
            joinCode: verifiedCode,
            profileId: ensureProfileId(selectedProfileId),
            idempotencyKey: getJoinIdempotencyKey(),
          },
        },
      });
    } catch {
      // The onError callback already surfaced the message; this catch only
      // keeps the rejected mutate promise from escaping the click handler.
    }
  };

  const selectionReady = isJoinSelectionReady(joinInfo, selectedProfileId, verifiedCode);

  // Join stays disabled once the current selection has succeeded, so a second
  // click cannot mint a fresh idempotency key and stack a conflict on success.
  const joinDisabled = isJoinDisabled(joining, lookupLoading, selectionReady) || joinCompleted;

  return (
    <Stack spacing={3}>
      <ConditionalErrorAlert message={lookupMessage} />
      <ConditionalErrorAlert message={profilesMessage} />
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

      <JoinSubmitButton
        disabled={joinDisabled}
        joining={joining}
        onJoin={() => {
          void handleSubmit();
        }}
      />

      {joinMessage && <JoinSuccessPanel message={joinMessage} />}
    </Stack>
  );
};
