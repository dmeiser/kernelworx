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
import { useLazyQuery, useMutation, useQuery } from '@apollo/client/react';
import { Alert, Box, Button, Card, CardContent, Chip, Stack, TextField, Typography } from '@mui/material';
import HowToRegIcon from '@mui/icons-material/HowToReg';
import {
  CREATE_CAMPAIGN,
  GET_UNIT_CAMPAIGN_JOIN_CONTEXT,
  GET_UNIT_CAMPAIGN_JOIN_INFO,
  JOIN_UNIT_CAMPAIGN,
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
} from '../lib/graphql';
import { JoinProfilePicker } from '../components/JoinProfilePicker';
import { ErrorAlert, ErrorNote } from '../components/ErrorAlert';
import { PageHeader } from '../components/PageHeader';
import { DateRangeSection, ManualCampaignFields } from '../components/CampaignFormSections';
import type { CatalogOption } from '../components/CatalogSection';
import { useCreateCampaignValidation } from '../hooks/useCreateCampaignValidation';
import { buildManualCampaignFields, type CreateCampaignInput } from '../hooks/useCreateCampaignSubmit';
import { dateToISO } from '../lib/date-utils';
import { ensureProfileId } from '../lib/ids';
import {
  createWriteIntent,
  joinableProfiles,
  newIdempotencyKey,
  refreshQuery,
  scoutReportPath,
  scoutSignupsPath,
} from '../lib/units';
import type {
  GqlGetUnitCampaignJoinContextQuery,
  GqlGetUnitCampaignJoinInfoQuery,
  GqlJoinUnitCampaignMutation,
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

  // Apollo v4 answers a lazy query through its result object rather than through
  // completion callbacks, so the preview and the server's refusal are read from that
  // result. The code that was looked up is held separately: editing the field
  // afterwards must not re-point the preview at whatever the new text names.
  const [lookupJoinInfo, lookup] = useLazyQuery<GqlGetUnitCampaignJoinInfoQuery>(GET_UNIT_CAMPAIGN_JOIN_INFO);
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, { variables: { limit: 100 } });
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
        <JoinProfileCard
          preview={preview}
          joined={joined}
          profiles={joinableProfiles(readProfiles(profiles.data), shares.data?.listMyShares)}
          joinCode={lookedUpCode}
          onJoined={setJoined}
          onProfileUsed={() => Promise.all([profiles.refetch(), shares.refetch()])}
        />
      )}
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
  const [draft, setDraft] = useState<NewCampaignDraft>(() => draftFromPreview(preview));
  const [unitExpanded, setUnitExpanded] = useState(false);
  useEffect(() => {
    setDraft((current) => ({
      ...current,
      campaignName: preview.campaignName,
      campaignYear: preview.campaignYear,
    }));
  }, [preview.campaignName, preview.campaignYear]);
  const listedCampaignId = profileCampaignId(profiles, profileId);
  const needsContext = Boolean(profileId) && listedCampaignId === null;
  // Apply a profile's context once per selection so a background refetch never
  // overwrites edits, while switching profiles and returning re-applies defaults.
  const appliedContextScope = useRef('');
  const onContextResolved = useCallback(
    (context: JoinContext) => {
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
    [joinCode, profileId],
  );
  const { context: joinContext, loading: contextLoading, error: contextError, retry: retryContext } = useJoinContextDraft(
    joinCode,
    profileId,
    needsContext,
    onContextResolved,
  );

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
    listedCampaignId,
    draft,
    validateDraft,
    joinCode,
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
      draft={draft}
      onDraftChange={setDraft}
      unitExpanded={unitExpanded}
      onUnitExpandedChange={setUnitExpanded}
      joining={joining}
      creating={creating}
      contextLoading={contextLoading}
      hasCampaign={existingCampaignId !== null}
      joinContext={joinContext}
      contextError={contextError}
      onRetryContext={retryContext}
      mutationError={error}
      onJoin={join}
    />
  );
};

function profileCampaignId(profiles: ScoutProfile[], profileId: string): string | null {
  return profiles.find((profile) => profile.profileId === profileId)?.latestCampaign?.campaignId ?? null;
}

function hasCampaignFields(draft: NewCampaignDraft): boolean {
  return Boolean(draft.catalogId && draft.campaignName.trim());
}

function canSubmitJoin(
  profileId: string,
  busy: boolean,
  needsCampaign: boolean,
  draft: NewCampaignDraft,
  contextReady: boolean,
): boolean {
  return Boolean(profileId) && !busy && (!needsCampaign || (contextReady && hasCampaignFields(draft)));
}

const JoinProfileBody: React.FC<{
  preview: JoinPreview;
  profiles: ScoutProfile[];
  profileId: string;
  onProfileChange: (profileId: string) => void;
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
    draft,
  });
  const error = mutationError ?? (contextError ? readMutationError(contextError, 'Could not load the campaign details for this profile.') : null);

  return (
    <Card variant="outlined">
      <CardContent>
        <Typography variant="h6" gutterBottom>
          Which Scout profile is joining?
        </Typography>
        <Stack spacing={2}>
          <JoinProfilePicker profiles={profiles} value={profileId} onChange={onProfileChange} disabled={busy} />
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
  draft: NewCampaignDraft;
}) {
  const needsCampaign = Boolean(input.profileId) && !input.hasCampaign;
  const busy = input.joining || input.creating || input.contextLoading;
  return {
    needsCampaign,
    busy,
    canSubmit: canSubmitJoin(input.profileId, busy, needsCampaign, input.draft, input.contextReady),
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

function buildCreateInput(profileId: string, draft: NewCampaignDraft, idempotencyKey: string): CreateCampaignInput {
  return {
    ...buildManualCampaignFields(draft),
    profileId,
    startDate: dateToISO(draft.startDate) || undefined,
    endDate: dateToISO(draft.endDate) || undefined,
    idempotencyKey,
  };
}

function useCreateAndJoin({
  campaignName,
  profileId,
  listedCampaignId,
  draft,
  validateDraft,
  joinCode,
  onJoined,
  onProfileUsed,
}: {
  campaignName: string;
  profileId: string;
  listedCampaignId: string | null;
  draft: NewCampaignDraft;
  validateDraft: () => string | null;
  joinCode: string;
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
  });
  const [createCampaign, { loading: creating }] = useMutation<{ createCampaign: { campaignId: string } }>(CREATE_CAMPAIGN);

  const existingCampaignId = listedCampaignId ?? createdByProfile[profileId] ?? null;

  const createAndRemember = async (): Promise<string> => {
    const intent = createIntents.current.get(profileId) ?? createWriteIntent();
    createIntents.current.set(profileId, intent);
    const body = buildCreateInput(profileId, draft, '');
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
  return `Your membership in ${notice.campaignName} is ${notice.status}.`;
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
