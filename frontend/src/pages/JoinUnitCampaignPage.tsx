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
import type { ApolloClient } from '@apollo/client';
import { isNotFoundError } from '../lib/api-utils';
import { LIST_CAMPAIGNS_BY_PROFILE, LIST_MY_SHARES } from '../lib/graphql';
import { createIdempotencyKey } from '../lib/idempotency';
import { ensureCatalogId } from '../lib/ids';
import { fetchAllMyProfiles, type MyProfile } from '../lib/myProfiles';
import { JOIN_UNIT_CAMPAIGN, UNIT_CAMPAIGN_JOIN_INFO } from '../lib/unitGraphql';
import type {
  GqlJoinUnitCampaignMutation,
  GqlListCampaignsByProfileQuery,
  GqlListMySharesQuery,
  GqlUnitCampaignJoinInfoQuery,
} from '../types/graphql-generated';

export type JoinInfo = NonNullable<GqlUnitCampaignJoinInfoQuery['unitCampaignJoinInfo']>;
export type CampaignOption = GqlListCampaignsByProfileQuery['listCampaignsByProfile']['campaigns'][number];
export interface JoinableProfile {
  profileId: string;
  sellerName: string;
  isOwner?: boolean | null;
  permissions?: ReadonlyArray<string> | null;
}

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
const canJoinWithProfile = (profile: JoinableProfile): boolean =>
  profile.isOwner === true || (profile.permissions ?? []).includes('WRITE');

/** Keeps only the profiles the caller may join a campaign with. */
const accessibleProfiles = (profiles: JoinableProfile[]): JoinableProfile[] => profiles.filter(canJoinWithProfile);

/** Merges owned profiles and shared profiles by profileId (owned wins on overlap). */
const mergeProfiles = (
  owned: MyProfile[],
  shared: GqlListMySharesQuery['listMyShares'],
): JoinableProfile[] => {
  const byId = new Map<string, JoinableProfile>();
  for (const profile of owned) {
    byId.set(profile.profileId, profile);
  }
  for (const share of shared) {
    if (!byId.has(share.profileId)) {
      byId.set(share.profileId, { ...share, isOwner: false });
    }
  }
  return Array.from(byId.values());
};

/** Fetches owned profiles and shared profiles together, then returns joinable ones. */
async function fetchAllJoinableProfiles(client: ApolloClient): Promise<JoinableProfile[]> {
  const [owned, sharesResult] = await Promise.all([
    fetchAllMyProfiles(client),
    client.query<GqlListMySharesQuery>({ query: LIST_MY_SHARES, fetchPolicy: 'network-only' }),
  ]);
  if (sharesResult.error) {
    throw sharesResult.error;
  }
  return accessibleProfiles(mergeProfiles(owned, sharesResult.data?.listMyShares ?? []));
}

export interface LookupOutcome {
  info: JoinInfo | null;
  message: string;
}

/** Loads campaigns for a profile and throws on GraphQL error. */
async function fetchCampaignsForProfile(client: ApolloClient, profileId: string): Promise<CampaignOption[]> {
  const { data, error } = await client.query<GqlListCampaignsByProfileQuery>({
    query: LIST_CAMPAIGNS_BY_PROFILE,
    variables: { profileId },
    fetchPolicy: 'network-only',
  });
  if (error) {
    throw error;
  }
  return extractCampaigns(data);
}

/**
 * Maps a lookup error onto a user-facing message, handling NOT_FOUND distinctly.
 */
const resolveLookupError = (error: unknown): string =>
  isNotFoundError(error) ? NOT_FOUND_MESSAGE : getErrorMessage(error, LOOKUP_FALLBACK_MESSAGE);

/**
 * Maps a finished lookup (data, error, or neither) onto what the page shows:
 * the campaign details, or a clear not-found/error message.
 */
const resolveLookupOutcome = (data: GqlUnitCampaignJoinInfoQuery | undefined, error: unknown): LookupOutcome => {
  if (error) {
    return { info: null, message: resolveLookupError(error) };
  }
  const info = data?.unitCampaignJoinInfo ?? null;
  return info === null ? { info: null, message: NOT_FOUND_MESSAGE } : { info, message: '' };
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
const describeProfileOption = (profile: JoinableProfile): string =>
  `${profile.sellerName}${profile.isOwner === true ? ' (Owner)' : ' (Shared)'}`;

/** Normalizes a catalog ID to canonical `CATALOG#...` form for comparison. */
const normalizeCatalogId = (catalogId: string | null | undefined): string =>
  ensureCatalogId(catalogId?.trim()) ?? '';

/** True when a seller campaign matches the unit campaign's catalog (or none is set). */
const isCampaignCatalogMatch = (campaign: CampaignOption, joinInfo: JoinInfo | null): boolean => {
  const targetCatalog = normalizeCatalogId(joinInfo?.catalogId);
  if (targetCatalog === '') {
    return true;
  }
  return normalizeCatalogId(campaign.catalogId) === targetCatalog;
};

/** True when the profile has campaigns, but none match the unit campaign's catalog. */
const hasNoMatchingCampaigns = (campaigns: CampaignOption[], joinInfo: JoinInfo | null): boolean =>
  campaigns.length > 0 && campaigns.every((campaign) => !isCampaignCatalogMatch(campaign, joinInfo));

/** Informational alert copy when no campaign on the profile uses the required catalog. */
const noMatchingCatalogMessage = (joinInfo: JoinInfo | null): string =>
  `No campaigns on this profile use the required catalog (${joinInfo?.catalogName ?? joinInfo?.catalogId ?? ''}).`;

/** True when the selected campaign exists and matches the unit campaign's catalog. */
const selectedCampaignMatchesCatalog = (
  campaigns: CampaignOption[],
  selectedCampaignId: string,
  joinInfo: JoinInfo | null,
): boolean => {
  const selected = campaigns.find((campaign) => campaign.campaignId === selectedCampaignId);
  return selected !== undefined && isCampaignCatalogMatch(selected, joinInfo);
};

/** Campaign option label: name, year, and mismatch suffix when catalogs differ. */
const describeCampaignOption = (campaign: CampaignOption, matchesCatalog = true): string => {
  const label = `${campaign.campaignName} (${campaign.campaignYear})`;
  return matchesCatalog ? label : `${label} (different catalog)`;
};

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

const NoMatchingCatalogAlert: React.FC<{ campaigns: CampaignOption[]; joinInfo: JoinInfo | null }> = ({
  campaigns,
  joinInfo,
}) =>
  hasNoMatchingCampaigns(campaigns, joinInfo) ? (
    <Alert severity="info">{noMatchingCatalogMessage(joinInfo)}</Alert>
  ) : null;

const CampaignSection: React.FC<{
  campaigns: CampaignOption[];
  joinInfo: JoinInfo | null;
  loading: boolean;
  hasError: boolean;
  value: string;
  onChange: (campaignId: string) => void;
  disabled: boolean;
}> = ({ campaigns, joinInfo, loading, hasError, value, onChange, disabled }) => {
  if (loading) {
    return (
      <Stack spacing={1}>
        <Typography variant="h6">Select Campaign</Typography>
        <LoadingState minHeight="80px" size={30} />
      </Stack>
    );
  }
  if (hasError) {
    return (
      <Stack spacing={1}>
        <Typography variant="h6">Select Campaign</Typography>
        <Typography color="text.secondary">Campaigns could not be loaded.</Typography>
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
    <Stack spacing={1}>
      <NoMatchingCatalogAlert campaigns={campaigns} joinInfo={joinInfo} />
      <FormControl fullWidth disabled={disabled}>
        <InputLabel id="join-campaign-label">Campaign</InputLabel>
        <Select labelId="join-campaign-label" value={value} label="Campaign" onChange={(e) => onChange(e.target.value)}>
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
    </Stack>
  );
};

const isJoinSelectionReady = (
  joinInfo: JoinInfo | null,
  selectedProfileId: string,
  selectedCampaignId: string,
  verifiedCode: string,
  campaigns: CampaignOption[],
): boolean =>
  isSelectionReady(joinInfo, selectedProfileId, selectedCampaignId) &&
  verifiedCode !== '' &&
  selectedCampaignMatchesCatalog(campaigns, selectedCampaignId, joinInfo);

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
  const urlCode = searchParams.get('code') ?? '';

  const [joinCode, setJoinCode] = useState(urlCode);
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
  const lastUrlCodeRef = useRef<string | null>(null);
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

  const runLookup = useCallback((code: string) => {
    const normalized = trimCode(code);
    pendingLookupCodeRef.current = normalized;
    setJoinInfo(null);
    setVerifiedCode('');
    setLookupMessage('');
    rotateJoinIdempotencyKey();
    void lookupJoinInfo({ variables: { joinCode: normalized } });
  }, [lookupJoinInfo, rotateJoinIdempotencyKey]);

  // Sync the input and trigger a lookup whenever ?code= changes (including mount).
  useEffect(() => {
    if (urlCode === lastUrlCodeRef.current) {
      return;
    }
    lastUrlCodeRef.current = urlCode;
    setJoinCode(urlCode);
    if (urlCode !== '') {
      runLookup(urlCode);
      return;
    }
    setJoinInfo(null);
    setVerifiedCode('');
    setLookupMessage('');
    rotateJoinIdempotencyKey();
  }, [urlCode, runLookup, rotateJoinIdempotencyKey]);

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

  const loadCampaigns = useCallback(async (profileId: string) => {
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
  }, [apolloClient]);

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
            profileId: selectedProfileId,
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
    <Container maxWidth="sm" sx={{ py: 3 }}>
      <PageHeader title="Join a Unit Campaign" subtitle="Enter the join code your unit administrator shared" />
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
  mergeProfiles,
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
  normalizeCatalogId,
  isCampaignCatalogMatch,
  hasNoMatchingCampaigns,
  noMatchingCatalogMessage,
  selectedCampaignMatchesCatalog,
};
/* eslint-enable react-refresh/only-export-components */
