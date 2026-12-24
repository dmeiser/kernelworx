/**
 * The Scout-side join screen (Show & Sell §1.6.3).
 *
 * A join code is the only credential a participant needs, and it buys exactly the
 * preview the server projects: Unit name, campaign name and year, catalog name, and
 * whether the campaign is open. Nothing about the roster, the inventory, or another
 * Scout appears here because nothing about them is answerable to a code.
 *
 * Joining is an act of the Scout, not an appointment by a Unit Admin: the profile is
 * chosen from the caller's own Scout profiles and the server re-checks Owner or WRITE
 * on it. A code that is unknown, expired, or points at a closed campaign answers
 * identically, so this screen cannot be walked to enumerate Units.
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useApolloClient, useLazyQuery, useMutation, useQuery } from '@apollo/client/react';
import { Alert, Box, Button, Card, CardContent, Chip, MenuItem, Stack, TextField, Typography } from '@mui/material';
import HowToRegIcon from '@mui/icons-material/HowToReg';
import {
  CREATE_CAMPAIGN,
  GET_UNIT_CAMPAIGN_JOIN_CONTEXT,
  GET_UNIT_CAMPAIGN_JOIN_INFO,
  JOIN_UNIT_CAMPAIGN,
  LIST_JOIN_CAMPAIGNS_BY_PROFILE,
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
} from '../lib/graphql';
import { ConnectionRestNotice } from '../components/ConnectionRestNotice';
import { JoinProfilePicker } from '../components/JoinProfilePicker';
import { ErrorAlert, ErrorNote } from '../components/ErrorAlert';
import { LoadingState } from '../components/LoadingState';
import { PageHeader } from '../components/PageHeader';
import { DateRangeSection, ManualCampaignFields } from '../components/CampaignFormSections';
import type { CatalogOption } from '../components/CatalogSection';
import { useCompleteMyProfiles, type CompleteMyProfilesResult } from '../hooks/useCompleteMyProfiles';
import { useCreateCampaignValidation } from '../hooks/useCreateCampaignValidation';
import { buildManualCampaignFields, type CreateCampaignInput } from '../hooks/useCreateCampaignSubmit';
import { dateToISO } from '../lib/date-utils';
import { ensureProfileId } from '../lib/ids';
import { drainTokenConnection, TokenPageLimitError } from '../lib/tokenConnection';
import { isRetryableReportError, ReportLoadError } from '../lib/reportLoader';
import { rosterStateLabel } from '../lib/sellerReport';
import {
  createWriteIntent,
  joinableProfiles,
  newIdempotencyKey,
  notifyScoutCampaignJoinsChanged,
  refreshQuery,
  scoutReportPath,
  scoutSignupsPath,
} from '../lib/units';
import type {
  GqlGetUnitCampaignJoinContextQuery,
  GqlGetUnitCampaignJoinInfoQuery,
  GqlJoinUnitCampaignMutation,
  GqlListJoinCampaignsByProfileQuery,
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
type ScoutCampaign = GqlListJoinCampaignsByProfileQuery['listCampaignsByProfile']['campaigns'][number];

const CAMPAIGNS_PAGE_LIMIT = 100;
const MAX_CAMPAIGN_PAGES = 20;
const LOAD_CAMPAIGNS_ERROR_MESSAGE = 'Could not load all campaigns for this Scout.';
const STALLED_CURSOR_ERROR_MESSAGE =
  'Campaign pagination repeated a page; not all campaigns could be loaded for this Scout.';
const PAGE_CAP_ERROR_MESSAGE = 'This Scout has more campaigns than can be listed here; not all campaigns could be loaded.';

class NonRetryableCampaignLoadError extends Error {}

interface NewCampaignDraft {
  catalogId: string;
  campaignName: string;
  campaignYear: number;
  unitType: string;
  unitNumber: string;
  city: string;
  state: string;
  startDate: string;
  endDate: string;
}

function draftFromPreview(preview: JoinPreview): NewCampaignDraft {
  return {
    catalogId: '',
    campaignName: preview.campaignName,
    campaignYear: preview.campaignYear,
    unitType: '',
    unitNumber: '',
    city: '',
    state: '',
    startDate: '',
    endDate: '',
  };
}

function readPreview(data: GqlGetUnitCampaignJoinInfoQuery | undefined): JoinPreview | null {
  return data?.unitCampaignJoinInfo ?? null;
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

  // Apollo v4 answers a lazy query through its result object rather than through
  // completion callbacks, so the preview and the server's refusal are read from that
  // result. The code that was looked up is held separately: editing the field
  // afterwards must not re-point the preview at whatever the new text names.
  const [lookupJoinInfo, lookup] = useLazyQuery<GqlGetUnitCampaignJoinInfoQuery>(GET_UNIT_CAMPAIGN_JOIN_INFO);
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, { variables: { limit: 100 } });
  const allProfiles = useCompleteMyProfiles(profiles.data);
  // A profile shared with WRITE joins on the holder's behalf, so the picker's list is
  // both sources; a failed shares read simply leaves the owned profiles.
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
      {preview && (
        <JoinProfileSection
          preview={preview}
          joined={joined}
          profilesQuery={profiles}
          allProfiles={allProfiles}
          shares={shares.data?.listMyShares}
          joinCode={lookedUpCode}
          onJoined={setJoined}
          onProfileUsed={() => Promise.all([allProfiles.refresh(profiles.refetch), shares.refetch()])}
        />
      )}
      <JoinedNoticeAlert notice={joined} />
    </>
  );
};

function isWaitingForInitialProfiles(
  profilesQuery: { loading: boolean; data?: unknown },
  allProfiles: Pick<CompleteMyProfilesResult, 'loadingRest' | 'hasCompletePages'>,
): boolean {
  return (profilesQuery.loading && !profilesQuery.data) || (allProfiles.loadingRest && !allProfiles.hasCompletePages);
}

const ProfileLoadAlerts: React.FC<{
  firstPageFailed: boolean;
  restFailed: boolean;
  restLoading: boolean;
}> = ({ firstPageFailed, restFailed, restLoading }) => (
  <>
    {firstPageFailed && (
      <ErrorAlert
        sx={{ mb: 2 }}
        message="Your Scout profiles could not be read, so some Scouts may not appear here."
      />
    )}
    {restFailed && (
      <ErrorAlert
        sx={{ mb: 2 }}
        message="Could not load all of your Scout profiles, so some Scouts may not appear here."
      />
    )}
    {restLoading && <ConnectionRestNotice loading failed={false} />}
  </>
);

function shouldShowProfileCard(firstPageFailed: boolean, profileCount: number): boolean {
  return !firstPageFailed || profileCount > 0;
}

const JoinProfileSection: React.FC<{
  preview: JoinPreview;
  joined: JoinedNotice | null;
  profilesQuery: { loading: boolean; error?: unknown; data?: unknown };
  allProfiles: CompleteMyProfilesResult;
  shares: GqlListMySharesQuery['listMyShares'] | undefined;
  joinCode: string;
  onJoined: (notice: JoinedNotice) => void;
  onProfileUsed: () => Promise<unknown>;
}> = ({ preview, joined, profilesQuery, allProfiles, shares, joinCode, onJoined, onProfileUsed }) => {
  const waiting = isWaitingForInitialProfiles(profilesQuery, allProfiles);
  const [hasMountedCard, setHasMountedCard] = useState(false);
  useEffect(() => {
    if (!waiting) setHasMountedCard(true);
  }, [waiting]);
  if (waiting && !hasMountedCard) return <LoadingState minHeight="120px" />;
  const firstPageFailed = Boolean(profilesQuery.error) && !profilesQuery.data;
  const profiles = joinableProfiles(allProfiles.profiles, shares);
  return (
    <>
      <ProfileLoadAlerts
        firstPageFailed={firstPageFailed}
        restFailed={allProfiles.failedRest}
        restLoading={allProfiles.loadingRest}
      />
      {shouldShowProfileCard(firstPageFailed, profiles.length) && (
        <JoinProfileCard
          preview={preview}
          joined={joined}
          profiles={profiles}
          joinCode={joinCode}
          onJoined={onJoined}
          onProfileUsed={onProfileUsed}
        />
      )}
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

/**
 * A message typed by the caller and a refusal from the server are different facts;
 * only one is shown, because "enter the code" above "that code is not known" reads
 * as though both happened.
 */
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

/**
 * Joining is a mutation of the Scout's own campaign, so it is issued here rather
 * than in the page: the page keeps the preview, and this card keeps the profile
 * choice and whatever the server said about the attempt.
 */
type JoinContext = NonNullable<GqlGetUnitCampaignJoinContextQuery['unitCampaignJoinContext']>;

function useJoinContextDraft(
  joinCode: string,
  profileId: string,
  enabled: boolean,
  onResolved: (context: JoinContext) => void,
) {
  const { data, loading, error, refetch } = useQuery<GqlGetUnitCampaignJoinContextQuery>(GET_UNIT_CAMPAIGN_JOIN_CONTEXT, {
    variables: { joinCode, profileId: ensureProfileId(profileId) },
    skip: !enabled,
    fetchPolicy: 'network-only',
  });
  const context = enabled ? data?.unitCampaignJoinContext ?? null : null;
  useEffect(() => {
    if (context) onResolved(context);
  }, [context, onResolved]);
  return { context, loading: enabled && loading, error, retry: () => void refetch() };
}

const JoinProfileCard: React.FC<{
  preview: JoinPreview;
  joined: JoinedNotice | null;
  profiles: ScoutProfile[];
  joinCode: string;
  onJoined: (notice: JoinedNotice) => void;
  onProfileUsed: () => Promise<unknown>;
}> = ({ preview, joined, profiles, joinCode, onJoined, onProfileUsed }) => {
  const [profileId, setProfileId] = useState('');
  const [manualSelection, setManualSelection] = useState({ scope: '', campaignId: '' });
  const [draft, setDraft] = useState<NewCampaignDraft>(() => draftFromPreview(preview));
  const [unitExpanded, setUnitExpanded] = useState(false);
  useEffect(() => {
    setDraft((current) => ({
      ...current,
      campaignName: preview.campaignName,
      campaignYear: preview.campaignYear,
    }));
  }, [preview.campaignName, preview.campaignYear]);
  const selectionScope = `${joinCode}:${profileId}`;
  const selectedCampaignId = manualSelection.scope === selectionScope ? manualSelection.campaignId : '';
  const listedCampaignId = profileCampaignId(profiles, profileId);
  const hasListedCampaign = listedCampaignId !== null;
  const profileCampaigns = useProfileCampaigns(activeProfileForCampaigns(hasListedCampaign, joined, profileId));
  // Apply a profile's context once per selection so a background refetch never
  // overwrites edits, while switching profiles and returning re-applies defaults.
  const appliedContextScope = useRef('');
  const onContextResolved = useCallback(
    (context: JoinContext) => {
      if (hasListedCampaign) return;
      const scope = `${joinCode}:${profileId}`;
      if (appliedContextScope.current === scope) return;
      appliedContextScope.current = scope;
      setUnitExpanded(Boolean(context.unitType));
      setDraft((current) => ({
        ...current,
        catalogId: context.catalogId,
        unitType: context.unitType,
        unitNumber: String(context.unitNumber),
        city: context.city,
        state: context.state,
      }));
    },
    [hasListedCampaign, joinCode, profileId],
  );
  const { context: joinContext, loading: contextLoading, error: contextError, retry: retryContext } = useJoinContextDraft(
    joinCode,
    profileId,
    Boolean(profileId),
    onContextResolved,
  );
  const requiredCatalogId = contextReadyCatalogId(joinContext, contextError);
  const selection = resolveCampaignSelection({
    listedCampaignId,
    selectedCampaignId,
    profileCampaigns,
    requiredCatalogId,
    contextLoading,
    contextFailed: Boolean(contextError),
  });

  const { validateUnitFields, validateCampaignYear } = useCreateCampaignValidation(
    profileId,
    draft.campaignName,
    draft.catalogId,
    false,
    draft.unitType,
    draft.unitNumber,
    draft.city,
    draft.state,
    draft.campaignYear,
  );
  const validateDraft = () => validateUnitFields().error ?? validateCampaignYear().error;
  const { error, joining, creating, existingCampaignId, clearError, join } = useCreateAndJoin({
    campaignName: preview.campaignName,
    profileId,
    listedCampaignId: selection.listedCampaignId,
    draft,
    validateDraft,
    joinCode,
    unitCampaignJoinId: contextReadyUnitCampaignId(joinContext, contextError),
    onJoined,
    onProfileUsed,
  });

  // The card exists only once a code has resolved to an open campaign, and only
  // until the join lands; both are stated before the write so the write can assume
  // the campaign it is naming.
  if (joined) return null;

  return (
    <JoinProfileBody
      preview={preview}
      profiles={profiles}
      profileId={profileId}
      onProfileChange={(nextProfileId) => {
        setProfileId(nextProfileId);
        setManualSelection({ scope: '', campaignId: '' });
        appliedContextScope.current = '';
        // Never leak one Scout's catalog or Unit details into another's draft.
        setDraft((current) => ({
          ...current,
          catalogId: '',
          unitType: '',
          unitNumber: '',
          city: '',
          state: '',
        }));
        clearError();
      }}
      hasListedCampaign={hasListedCampaign}
      profileCampaigns={profileCampaigns}
      requiredCatalogId={requiredCatalogId}
      activeCampaignId={selection.activeCampaignId}
      campaignSelectionBlocked={selection.blocked}
      onCampaignChange={(nextCampaignId) => {
        setManualSelection({ scope: selectionScope, campaignId: nextCampaignId });
        clearError();
      }}
      draft={draft}
      onDraftChange={setDraft}
      unitExpanded={unitExpanded}
      onUnitExpandedChange={setUnitExpanded}
      joining={joining}
      creating={creating}
      contextLoading={contextLoading}
      hasCampaign={hasListedCampaign || existingCampaignId !== null}
      joinContext={joinContext}
      contextError={contextError}
      onRetryContext={retryContext}
      mutationError={error}
      onJoin={async () => {
        if (selection.blocked) return;
        await join();
      }}
    />
  );
};

function contextReadyCatalogId(joinContext: JoinContext | null, contextError: unknown): string {
  return joinContext && !contextError ? joinContext.catalogId : '';
}

function contextReadyUnitCampaignId(joinContext: JoinContext | null, contextError: unknown): string {
  return joinContext && !contextError ? joinContext.unitCampaignId : '';
}

function activeProfileForCampaigns(
  hasListedCampaign: boolean,
  joined: JoinedNotice | null,
  profileId: string,
): string {
  return hasListedCampaign && !joined ? profileId : '';
}

function isCampaignSelectionBlocked(input: {
  activeCampaignId: string;
  selectedCampaignId: string;
  profileCampaigns: ProfileCampaignsState;
  requiredCatalogId: string;
  contextLoading: boolean;
  contextFailed: boolean;
}): boolean {
  if (input.profileCampaigns.loading || input.contextLoading || input.contextFailed || !input.requiredCatalogId) {
    return true;
  }
  return isJoinSubmitDisabled(
    input.activeCampaignId,
    input.profileCampaigns.error,
    input.selectedCampaignId,
    input.profileCampaigns.campaigns,
    input.requiredCatalogId,
  );
}

function resolveCampaignSelection(input: {
  listedCampaignId: string | null;
  selectedCampaignId: string;
  profileCampaigns: ProfileCampaignsState;
  requiredCatalogId: string;
  contextLoading: boolean;
  contextFailed: boolean;
}): { activeCampaignId: string; listedCampaignId: string | null; blocked: boolean } {
  if (input.listedCampaignId === null) {
    return { activeCampaignId: '', listedCampaignId: null, blocked: false };
  }
  const activeCampaignId = resolveCampaignId(
    input.selectedCampaignId,
    input.listedCampaignId,
    input.profileCampaigns.campaigns,
    input.requiredCatalogId,
  );
  return {
    activeCampaignId,
    listedCampaignId: activeCampaignId || null,
    blocked: isCampaignSelectionBlocked({ ...input, activeCampaignId }),
  };
}

function profileCampaignId(profiles: ScoutProfile[], profileId: string): string | null {
  return profiles.find((profile) => profile.profileId === profileId)?.latestCampaign?.campaignId ?? null;
}

function isJoinSubmitDisabled(
  activeCampaignId: string,
  campaignsError: string | null,
  selectedCampaignId: string,
  campaigns: ScoutCampaign[],
  requiredCatalogId: string,
): boolean {
  if (!activeCampaignId) return true;
  if (!campaignsError) return false;
  return !findSelectableCampaign(selectedCampaignId, campaigns, requiredCatalogId);
}

interface ProfileCampaignsData {
  campaigns: ScoutCampaign[];
  loading: boolean;
  error: string | null;
  retryable: boolean;
}

interface ProfileCampaignsState extends ProfileCampaignsData {
  retry: () => void;
}

function isNonEmptyString(value: unknown): boolean {
  return typeof value === 'string' && value.length > 0;
}

function isValidCampaignItem(campaign: ScoutCampaign): boolean {
  return (
    isNonEmptyString(campaign.campaignId) &&
    isNonEmptyString(campaign.catalogId) &&
    isNonEmptyString(campaign.createdAt) &&
    Number.isFinite(Date.parse(campaign.createdAt))
  );
}

function appendUniqueCampaigns(
  collected: ScoutCampaign[],
  seenIds: Set<string>,
  incoming: readonly ScoutCampaign[],
): void {
  for (const campaign of incoming) {
    if (seenIds.has(campaign.campaignId)) continue;
    seenIds.add(campaign.campaignId);
    collected.push(campaign);
  }
}

function sortCampaignsNewestFirst(campaigns: ScoutCampaign[]): ScoutCampaign[] {
  return [...campaigns].sort(
    (a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt) || a.campaignId.localeCompare(b.campaignId),
  );
}

function mapCampaignLoadError(loadError: unknown): unknown {
  if (loadError instanceof TokenPageLimitError) {
    return new NonRetryableCampaignLoadError(PAGE_CAP_ERROR_MESSAGE);
  }
  if (loadError instanceof ReportLoadError) {
    if (loadError.failure === 'stalled-cursor') {
      return new NonRetryableCampaignLoadError(STALLED_CURSOR_ERROR_MESSAGE);
    }
    if (loadError.failure === 'aborted') return loadError;
    return new NonRetryableCampaignLoadError(LOAD_CAMPAIGNS_ERROR_MESSAGE);
  }
  return loadError;
}

async function fetchAllProfileCampaigns(
  client: ReturnType<typeof useApolloClient>,
  profileId: string,
  collected: ScoutCampaign[],
  signal: AbortSignal,
): Promise<void> {
  const seenIds = new Set<string>();
  try {
    await drainTokenConnection<ScoutCampaign>(
      {
        client,
        query: LIST_JOIN_CAMPAIGNS_BY_PROFILE,
        rootField: 'listCampaignsByProfile',
        rowsField: 'campaigns',
        variables: { profileId },
        signal,
      },
      {
        limit: CAMPAIGNS_PAGE_LIMIT,
        maxPages: MAX_CAMPAIGN_PAGES,
        onPage: (pageRows) => {
          if (!pageRows.every(isValidCampaignItem)) {
            throw new NonRetryableCampaignLoadError(LOAD_CAMPAIGNS_ERROR_MESSAGE);
          }
          appendUniqueCampaigns(collected, seenIds, pageRows);
        },
      },
    );
  } catch (loadError: unknown) {
    throw mapCampaignLoadError(loadError);
  }
}

function campaignLoadErrorMessage(loadError: unknown): string {
  if (loadError instanceof NonRetryableCampaignLoadError) return loadError.message;
  return LOAD_CAMPAIGNS_ERROR_MESSAGE;
}

function isRetryableCampaignLoadError(loadError: unknown): boolean {
  return !(loadError instanceof NonRetryableCampaignLoadError) && isRetryableReportError(loadError);
}

function mergeCampaigns(previous: ScoutCampaign[], collected: ScoutCampaign[]): ScoutCampaign[] {
  const merged = new Map<string, ScoutCampaign>();
  for (const campaign of previous) merged.set(campaign.campaignId, campaign);
  for (const campaign of collected) merged.set(campaign.campaignId, campaign);
  return sortCampaignsNewestFirst([...merged.values()]);
}

function useProfileCampaigns(profileId: string): ProfileCampaignsState {
  const client = useApolloClient();
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{ profileId: string; attempt: number } & ProfileCampaignsData>({
    profileId: '',
    attempt: 0,
    campaigns: [],
    loading: false,
    error: null,
    retryable: false,
  });

  useEffect(() => {
    if (!profileId) return;
    const controller = new AbortController();
    const collected: ScoutCampaign[] = [];
    setState((prev) => ({
      profileId,
      attempt,
      campaigns: prev.profileId === profileId ? prev.campaigns : [],
      loading: true,
      error: null,
      retryable: false,
    }));

    fetchAllProfileCampaigns(client, profileId, collected, controller.signal)
      .then(() => {
        if (!controller.signal.aborted) {
          setState({
            profileId,
            attempt,
            campaigns: sortCampaignsNewestFirst(collected),
            loading: false,
            error: null,
            retryable: false,
          });
        }
      })
      .catch((loadError: unknown) => {
        if (!controller.signal.aborted) {
          setState((prev) => ({
            profileId,
            attempt,
            campaigns: mergeCampaigns(prev.campaigns, collected),
            loading: false,
            error: campaignLoadErrorMessage(loadError),
            retryable: isRetryableCampaignLoadError(loadError),
          }));
        }
      });

    return () => {
      controller.abort();
    };
  }, [client, profileId, attempt]);

  const retry = () => setAttempt((count) => count + 1);
  if (!profileId) return { campaigns: [], loading: false, error: null, retryable: false, retry };
  if (state.profileId !== profileId) {
    return { campaigns: [], loading: true, error: null, retryable: false, retry };
  }
  if (state.attempt !== attempt) {
    return { campaigns: state.campaigns, loading: true, error: null, retryable: false, retry };
  }
  return {
    campaigns: state.campaigns,
    loading: state.loading,
    error: state.error,
    retryable: state.retryable,
    retry,
  };
}

function catalogMatches(campaign: ScoutCampaign, requiredCatalogId: string): boolean {
  return Boolean(requiredCatalogId) && campaign.catalogId === requiredCatalogId;
}

function findSelectableCampaign(
  campaignId: string,
  campaigns: ScoutCampaign[],
  requiredCatalogId: string,
): ScoutCampaign | undefined {
  if (!campaignId) return undefined;
  return campaigns.find(
    (campaign) => campaign.campaignId === campaignId && campaign.isActive && catalogMatches(campaign, requiredCatalogId),
  );
}

function isAutoSelectable(campaign: ScoutCampaign, requiredCatalogId: string): boolean {
  return campaign.isActive && !campaign.unitCampaignId && catalogMatches(campaign, requiredCatalogId);
}

function defaultCampaignId(latestCampaignId: string, campaigns: ScoutCampaign[], requiredCatalogId: string): string {
  const latest = findSelectableCampaign(latestCampaignId, campaigns, requiredCatalogId);
  if (latest && isAutoSelectable(latest, requiredCatalogId)) return latest.campaignId;
  const matching = campaigns.find((campaign) => isAutoSelectable(campaign, requiredCatalogId));
  return matching?.campaignId ?? '';
}

function resolveCampaignId(
  selectedCampaignId: string,
  latestCampaignId: string,
  campaigns: ScoutCampaign[],
  requiredCatalogId: string,
): string {
  const selected = findSelectableCampaign(selectedCampaignId, campaigns, requiredCatalogId);
  if (selected) return selected.campaignId;
  if (selectedCampaignId) return '';
  return defaultCampaignId(latestCampaignId, campaigns, requiredCatalogId);
}

function catalogNameSuffix(campaign: ScoutCampaign): string {
  const name = campaign.catalog?.catalogName;
  return name ? ` · ${name}` : '';
}

function campaignOptionLabel(campaign: ScoutCampaign): string {
  const base = `${campaign.campaignName} (${campaign.campaignYear})${catalogNameSuffix(campaign)}`;
  const joined = campaign.unitCampaignId ? ' · already joined' : '';
  const active = campaign.isActive ? '' : ' · inactive';
  return `${base}${joined}${active}`;
}

function campaignHelperText(loading: boolean, campaignCount: number): string {
  if (loading) return 'Loading campaigns for this Scout…';
  if (campaignCount === 0) return 'No campaigns found for this Scout.';
  return 'Choose the Scout campaign with the matching catalog to join.';
}

function selectedCampaignValue(value: string, campaigns: ScoutCampaign[]): string {
  return campaigns.some((campaign) => campaign.campaignId === value) ? value : '';
}

function isCampaignOptionDisabled(campaign: ScoutCampaign, requiredCatalogId: string): boolean {
  return !campaign.isActive || !catalogMatches(campaign, requiredCatalogId);
}

const CampaignLoadError: React.FC<{ error: string | null; retryable: boolean; onRetry: () => void }> = ({
  error,
  retryable,
  onRetry,
}) => {
  if (!error) return null;
  return (
    <Stack direction="row" spacing={1} alignItems="center">
      <ErrorNote message={error} />
      {retryable && (
        <Button size="small" onClick={onRetry} data-testid="retry-load-campaigns">
          Retry
        </Button>
      )}
    </Stack>
  );
};

const JoinCampaignPicker: React.FC<{
  campaigns: ScoutCampaign[];
  value: string;
  onChange: (campaignId: string) => void;
  requiredCatalogId: string;
  loading: boolean;
  error: string | null;
  retryable: boolean;
  onRetry: () => void;
  disabled?: boolean;
}> = ({ campaigns, value, onChange, requiredCatalogId, loading, error, retryable, onRetry, disabled }) => (
  <>
    <TextField
      select
      label="Scout campaign"
      value={selectedCampaignValue(value, campaigns)}
      onChange={(event) => onChange(event.target.value)}
      disabled={Boolean(disabled) || loading || campaigns.length === 0}
      helperText={campaignHelperText(loading, campaigns.length)}
      data-testid="join-campaign"
    >
      <MenuItem value="" disabled>
        Select a campaign
      </MenuItem>
      {campaigns.map((campaign) => (
        <MenuItem
          key={campaign.campaignId}
          value={campaign.campaignId}
          disabled={isCampaignOptionDisabled(campaign, requiredCatalogId)}
          data-testid={`join-campaign-option-${campaign.campaignId}`}
        >
          {campaignOptionLabel(campaign)}
        </MenuItem>
      ))}
    </TextField>
    <CampaignLoadError error={error} retryable={retryable} onRetry={onRetry} />
  </>
);

function hasCampaignFields(draft: NewCampaignDraft): boolean {
  return Boolean(draft.catalogId && draft.campaignName.trim());
}

function isDraftReady(needsCampaign: boolean, contextReady: boolean, draft: NewCampaignDraft): boolean {
  return !needsCampaign || (contextReady && hasCampaignFields(draft));
}

function canSubmitJoin(
  profileId: string,
  busy: boolean,
  needsCampaign: boolean,
  draft: NewCampaignDraft,
  contextReady: boolean,
  campaignSelectionBlocked: boolean,
): boolean {
  return Boolean(profileId) && !busy && !campaignSelectionBlocked && isDraftReady(needsCampaign, contextReady, draft);
}

const JoinContextRetry: React.FC<{ show: boolean; onRetry: () => void }> = ({ show, onRetry }) => {
  if (!show) return null;
  return (
    <Button size="small" onClick={onRetry} data-testid="retry-join-context">
      Retry loading campaign requirements
    </Button>
  );
};

function resolveJoinBodyError(mutationError: string | null, contextError: unknown): string | null {
  if (mutationError) return mutationError;
  if (!contextError) return null;
  return readMutationError(contextError, 'Could not load the campaign details for this profile.');
}

const JoinProfileBody: React.FC<{
  preview: JoinPreview;
  profiles: ScoutProfile[];
  profileId: string;
  onProfileChange: (profileId: string) => void;
  hasListedCampaign: boolean;
  profileCampaigns: ProfileCampaignsState;
  requiredCatalogId: string;
  activeCampaignId: string;
  campaignSelectionBlocked: boolean;
  onCampaignChange: (campaignId: string) => void;
  draft: NewCampaignDraft;
  onDraftChange: (draft: NewCampaignDraft) => void;
  unitExpanded: boolean;
  onUnitExpandedChange: (expanded: boolean) => void;
  joining: boolean;
  creating: boolean;
  contextLoading: boolean;
  hasCampaign: boolean;
  joinContext: JoinContext | null;
  contextError: unknown;
  onRetryContext: () => void;
  mutationError: string | null;
  onJoin: () => Promise<void>;
}> = ({
  preview,
  profiles,
  profileId,
  onProfileChange,
  hasListedCampaign,
  profileCampaigns,
  requiredCatalogId,
  activeCampaignId,
  campaignSelectionBlocked,
  onCampaignChange,
  draft,
  onDraftChange,
  unitExpanded,
  onUnitExpandedChange,
  joining,
  creating,
  contextLoading,
  hasCampaign,
  joinContext,
  contextError,
  onRetryContext,
  mutationError,
  onJoin,
}) => {
  const selectedProfile = profiles.find((profile) => profile.profileId === profileId);
  const { needsCampaign, busy, canSubmit } = joinFormState({
    profileId,
    hasCampaign,
    joining,
    creating,
    contextLoading,
    contextReady: Boolean(joinContext) && !contextError,
    campaignSelectionBlocked,
    draft,
  });
  const error = resolveJoinBodyError(mutationError, contextError);

  return (
    <Card variant="outlined">
      <CardContent>
        <Typography variant="h6" gutterBottom>
          Which Scout profile is joining?
        </Typography>
        <Stack spacing={2}>
          <JoinProfilePicker profiles={profiles} value={profileId} onChange={onProfileChange} disabled={busy} />
          {hasListedCampaign && (
            <JoinCampaignPicker
              campaigns={profileCampaigns.campaigns}
              value={activeCampaignId}
              onChange={onCampaignChange}
              requiredCatalogId={requiredCatalogId}
              loading={profileCampaigns.loading}
              error={profileCampaigns.error}
              retryable={profileCampaigns.retryable}
              onRetry={profileCampaigns.retry}
              disabled={busy}
            />
          )}
          <JoinContextRetry show={hasListedCampaign && Boolean(contextError)} onRetry={onRetryContext} />
          <JoinCreateFieldsGate
            show={needsCampaign}
            profile={selectedProfile}
            preview={preview}
            joinContext={joinContext}
            contextLoading={contextLoading}
            contextFailed={Boolean(contextError)}
            onRetryContext={onRetryContext}
            draft={draft}
            onDraftChange={onDraftChange}
            unitExpanded={unitExpanded}
            onUnitExpandedChange={onUnitExpandedChange}
            submitting={busy}
          />
          <ErrorNote message={error} />
          <JoinProfileActions
            joining={joining}
            creating={creating}
            hasCampaign={hasCampaign}
            canSubmit={canSubmit}
            onJoin={onJoin}
          />
        </Stack>
      </CardContent>
    </Card>
  );
};

function joinFormState(input: {
  profileId: string;
  hasCampaign: boolean;
  joining: boolean;
  creating: boolean;
  contextLoading: boolean;
  contextReady: boolean;
  campaignSelectionBlocked: boolean;
  draft: NewCampaignDraft;
}) {
  const needsCampaign = Boolean(input.profileId) && !input.hasCampaign;
  const busy = input.joining || input.creating || input.contextLoading;
  return {
    needsCampaign,
    busy,
    canSubmit: canSubmitJoin(
      input.profileId,
      busy,
      needsCampaign,
      input.draft,
      input.contextReady,
      input.campaignSelectionBlocked,
    ),
  };
}

const JoinCreateFieldsGate: React.FC<{
  show: boolean;
  profile: ScoutProfile | undefined;
  preview: JoinPreview;
  joinContext: JoinContext | null;
  contextLoading: boolean;
  contextFailed: boolean;
  onRetryContext: () => void;
  draft: NewCampaignDraft;
  onDraftChange: (draft: NewCampaignDraft) => void;
  unitExpanded: boolean;
  onUnitExpandedChange: (expanded: boolean) => void;
  submitting: boolean;
}> = ({
  show,
  profile,
  preview,
  joinContext,
  contextLoading,
  contextFailed,
  onRetryContext,
  draft,
  onDraftChange,
  unitExpanded,
  onUnitExpandedChange,
  submitting,
}) => {
  if (!show || !profile) return null;
  return (
    <JoinCampaignCreateFields
      preview={preview}
      sellerName={profile.sellerName}
      joinContext={joinContext}
      contextLoading={contextLoading}
      contextFailed={contextFailed}
      onRetryContext={onRetryContext}
      draft={draft}
      onDraftChange={onDraftChange}
      unitExpanded={unitExpanded}
      onUnitExpandedChange={onUnitExpandedChange}
      submitting={submitting}
    />
  );
};

const JoinProfileActions: React.FC<{
  joining: boolean;
  creating: boolean;
  hasCampaign: boolean;
  canSubmit: boolean;
  onJoin: () => Promise<void>;
}> = ({ joining, creating, hasCampaign, canSubmit, onJoin }) => (
  <Box>
    <JoinSubmit
      joining={joining}
      creating={creating}
      hasCampaign={hasCampaign}
      disabled={!canSubmit}
      onJoin={onJoin}
    />
  </Box>
);

function draftValidationMessage(draft: NewCampaignDraft, validateDraft: () => string | null): string | null {
  if (!draft.campaignName.trim()) return 'Enter a campaign name before creating it.';
  return validateDraft();
}

function readMutationError(cause: unknown, fallback: string): string {
  return cause instanceof Error && cause.message ? cause.message : fallback;
}

function buildCreateInput(
  profileId: string,
  draft: NewCampaignDraft,
  idempotencyKey: string,
  joinCode: string,
  unitCampaignJoinId: string,
): CreateCampaignInput {
  return {
    ...buildManualCampaignFields(draft),
    profileId,
    startDate: dateToISO(draft.startDate) || undefined,
    endDate: dateToISO(draft.endDate) || undefined,
    idempotencyKey,
    unitCampaignJoinCode: joinCode,
    unitCampaignJoinId,
  };
}

function useCreateAndJoin({
  campaignName,
  profileId,
  listedCampaignId,
  draft,
  validateDraft,
  joinCode,
  unitCampaignJoinId,
  onJoined,
  onProfileUsed,
}: {
  campaignName: string;
  profileId: string;
  listedCampaignId: string | null;
  draft: NewCampaignDraft;
  validateDraft: () => string | null;
  joinCode: string;
  unitCampaignJoinId: string;
  onJoined: (notice: JoinedNotice) => void;
  onProfileUsed: () => Promise<unknown>;
}) {
  const [error, setError] = useState<string | null>(null);
  // A campaign created by this card before its join failed is remembered per
  // profile, so a retry joins that campaign even if the profile refetch has not
  // landed yet rather than creating a duplicate.
  const [createdByProfile, setCreatedByProfile] = useState<Record<string, string>>({});
  // One WriteIntent per profile, so a retry after a lost response replays the
  // original write even if the user switched to another profile in between,
  // while an edited draft for that profile mints a fresh key.
  const createIntents = useRef(new Map<string, ReturnType<typeof createWriteIntent>>());
  const joinKeysByBody = useRef(new Map<string, string>());
  const [joinCampaign, { loading: joining }] = useMutation<GqlJoinUnitCampaignMutation>(JOIN_UNIT_CAMPAIGN, {
    refetchQueries: ['ListScoutCampaignJoins'],
    onCompleted: notifyScoutCampaignJoinsChanged,
  });
  const [createCampaign, { loading: creating }] = useMutation<{ createCampaign: { campaignId: string } }>(CREATE_CAMPAIGN);

  const existingCampaignId = listedCampaignId ?? createdByProfile[profileId] ?? null;

  const createAndRemember = async (): Promise<string> => {
    const intent = createIntents.current.get(profileId) ?? createWriteIntent();
    createIntents.current.set(profileId, intent);
    const body = buildCreateInput(profileId, draft, '', joinCode, unitCampaignJoinId);
    const input = { ...body, idempotencyKey: intent.keyFor(body) };
    const campaignId = await createNewCampaign(createCampaign, input);
    intent.reset();
    setCreatedByProfile((previous) => ({ ...previous, [profileId]: campaignId }));
    return campaignId;
  };

  const join = async () => {
    const validationMessage = existingCampaignId ? null : draftValidationMessage(draft, validateDraft);
    if (validationMessage) {
      setError(validationMessage);
      return;
    }
    setError(null);
    const progress: { step: 'create' | 'join' } = { step: 'create' };
    try {
      await attemptJoin(existingCampaignId, createAndRemember, progress, async (campaignId) => {
        const joinBody = { joinCode, campaignId };
        const joinScope = JSON.stringify(joinBody);
        const key = joinKeysByBody.current.get(joinScope) ?? newIdempotencyKey();
        joinKeysByBody.current.set(joinScope, key);
        const result = await joinCampaign({ variables: { input: { ...joinBody, idempotency: { idempotencyKey: key } } } });
        joinKeysByBody.current.delete(joinScope);
        onJoined({ campaignName, ...readMembership(result) });
        await refreshQuery(onProfileUsed);
      });
    } catch (mutationError) {
      const fallback = progress.step === 'create' ? 'Could not create the campaign.' : 'You could not join this campaign.';
      setError(readMutationError(mutationError, fallback));
      await refreshQuery(onProfileUsed);
    }
  };

  return { error, joining, creating, existingCampaignId, clearError: () => setError(null), join };
}

async function attemptJoin(
  existingCampaignId: string | null,
  createCampaign: () => Promise<string>,
  progress: { step: 'create' | 'join' },
  submitJoin: (campaignId: string) => Promise<void>,
): Promise<void> {
  if (existingCampaignId) {
    progress.step = 'join';
    await submitJoin(existingCampaignId);
    return;
  }
  const campaignId = await createCampaign();
  progress.step = 'join';
  await submitJoin(campaignId);
}

async function createNewCampaign(
  createCampaign: (options: { variables: { input: CreateCampaignInput } }) => Promise<{
    data?: { createCampaign?: { campaignId?: string | null } | null } | null;
  }>,
  input: CreateCampaignInput,
): Promise<string> {
  const { data } = await createCampaign({ variables: { input } });
  const campaignId = data?.createCampaign?.campaignId;
  if (!campaignId) throw new Error('Campaign creation did not return a campaign.');
  return campaignId;
}

const JoinCampaignCreateFields: React.FC<{
  preview: JoinPreview;
  sellerName: string;
  joinContext: JoinContext | null;
  contextLoading: boolean;
  contextFailed: boolean;
  onRetryContext: () => void;
  draft: NewCampaignDraft;
  onDraftChange: (draft: NewCampaignDraft) => void;
  unitExpanded: boolean;
  onUnitExpandedChange: (expanded: boolean) => void;
  submitting: boolean;
}> = ({
  preview,
  sellerName,
  joinContext,
  contextLoading,
  contextFailed,
  onRetryContext,
  draft,
  onDraftChange,
  unitExpanded,
  onUnitExpandedChange,
  submitting,
}) => (
  <Stack spacing={2} data-testid="join-create-campaign">
    <Typography variant="body2" color="text.secondary">
      {sellerName} has no campaign yet. Create one below to join {preview.campaignName} in one step.
    </Typography>
    {contextFailed && (
      <Alert
        severity="error"
        data-testid="join-context-error"
        action={
          <Button color="inherit" size="small" onClick={onRetryContext} data-testid="retry-join-context">
            Retry
          </Button>
        }
      >
        Could not load the campaign catalog and unit details.
      </Alert>
    )}
    <ManualCampaignFields
      catalogId={draft.catalogId}
      onCatalogChange={(catalogId) => onDraftChange({ ...draft, catalogId })}
      catalogsLoading={contextLoading}
      myCatalogs={[]}
      filteredPublicCatalogs={
        joinContext && !contextFailed
          ? [{ catalogId: joinContext.catalogId, catalogName: preview.catalogName } satisfies CatalogOption]
          : []
      }
      campaignName={draft.campaignName}
      onCampaignNameChange={(campaignName) => onDraftChange({ ...draft, campaignName })}
      campaignYear={draft.campaignYear}
      onCampaignYearChange={(campaignYear) => onDraftChange({ ...draft, campaignYear: Number.isNaN(campaignYear) ? 0 : campaignYear })}
      unitType={draft.unitType}
      onUnitTypeChange={(unitType) => onDraftChange({ ...draft, unitType })}
      unitNumber={draft.unitNumber}
      onUnitNumberChange={(unitNumber) => onDraftChange({ ...draft, unitNumber })}
      city={draft.city}
      onCityChange={(city) => onDraftChange({ ...draft, city })}
      state={draft.state}
      onStateChange={(state) => onDraftChange({ ...draft, state })}
      unitSectionExpanded={unitExpanded}
      onUnitSectionExpandedChange={onUnitExpandedChange}
      submitting={submitting}
      catalogTestId="join-create-catalog"
      nameTestId="join-create-campaign-name"
    />
    <DateRangeSection
      startDate={draft.startDate}
      onStartDateChange={(startDate) => onDraftChange({ ...draft, startDate })}
      endDate={draft.endDate}
      onEndDateChange={(endDate) => onDraftChange({ ...draft, endDate })}
      submitting={submitting}
    />
  </Stack>
);

function joinButtonLabel(joining: boolean, creating: boolean, hasCampaign: boolean): string {
  if (creating) return 'Creating…';
  if (joining) return 'Joining…';
  return hasCampaign ? 'Join campaign' : 'Create & join campaign';
}

const JoinSubmit: React.FC<{
  joining: boolean;
  creating: boolean;
  hasCampaign: boolean;
  disabled: boolean;
  onJoin: () => Promise<void>;
}> = ({ joining, creating, hasCampaign, disabled, onJoin }) => (
  <Button
    variant="contained"
    onClick={() => void onJoin()}
    disabled={joining || creating || disabled}
    data-testid="submit-join"
  >
    {joinButtonLabel(joining, creating, hasCampaign)}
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

/** ACTIVE is the state a fresh join lands in; anything else is named as it is. */
function joinedMessage(notice: JoinedNotice): string {
  if (notice.status === 'ACTIVE') return `Joined ${notice.campaignName}. Your Unit admin can now add you to events.`;
  return `Your membership in ${notice.campaignName} is ${rosterStateLabel(notice.status).toLowerCase()}.`;
}

function readMembership(result: { data?: GqlJoinUnitCampaignMutation | null }): {
  status: string;
  unitCampaignId: string;
  profileId: string;
} {
  const membership = result.data?.joinUnitCampaign;
  if (!membership) return { status: 'ACTIVE', unitCampaignId: '', profileId: '' };
  return {
    status: membership.status ?? 'ACTIVE',
    unitCampaignId: membership.unitCampaignId,
    profileId: membership.profileId,
  };
}
