import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Box, Button, Card, CardContent, MenuItem, Stack, TextField, Typography } from '@mui/material';
import { ConnectionRestNotice } from '../components/ConnectionRestNotice';
import { JoinProfilePicker } from '../components/JoinProfilePicker';
import type { JoinableProfile } from '../components/JoinProfilePicker';
import { ErrorAlert, ErrorNote } from '../components/ErrorAlert';
import { LoadingState } from '../components/LoadingState';
import { DateRangeSection, ManualCampaignFields } from '../components/CampaignFormSections';
import type { CatalogOption } from '../components/CatalogSection';
import type { CompleteMyProfilesResult } from '../hooks/useCompleteMyProfiles';
import { useCreateCampaignValidation } from '../hooks/useCreateCampaignValidation';
import { joinableProfiles } from '../lib/units';
import type { GqlListMySharesQuery } from '../types/graphql-generated';

import { activeProfileForCampaigns, contextReadyCatalogId, contextReadyUnitCampaignId, draftFromPreview, isWaitingForInitialProfiles, joinFormState, profileCampaignId, resolveJoinBodyError, shouldShowProfileCard } from './unitCampaignJoinModel';
import type { JoinContext, JoinPreview, JoinedNotice, NewCampaignDraft, ProfileCampaignsState, ScoutCampaign } from './unitCampaignJoinModel';
import { campaignHelperText, campaignOptionLabel, isCampaignOptionDisabled, resolveCampaignSelection, selectedCampaignValue, useProfileCampaigns } from './useProfileCampaigns';
import { useCreateAndJoin, useJoinContextDraft } from './useCreateAndJoin';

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

export const JoinProfileSection: React.FC<{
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
  const profiles = joinableProfiles<JoinableProfile>(allProfiles.profiles, shares);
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

const JoinProfileCard: React.FC<{
  preview: JoinPreview;
  joined: JoinedNotice | null;
  profiles: JoinableProfile[];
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

const JoinContextRetry: React.FC<{ show: boolean; onRetry: () => void }> = ({ show, onRetry }) => {
  if (!show) return null;
  return (
    <Button size="small" onClick={onRetry} data-testid="retry-join-context">
      Retry loading campaign requirements
    </Button>
  );
};

const JoinProfileBody: React.FC<{
  preview: JoinPreview;
  profiles: JoinableProfile[];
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

const JoinCreateFieldsGate: React.FC<{
  show: boolean;
  profile: JoinableProfile | undefined;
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
