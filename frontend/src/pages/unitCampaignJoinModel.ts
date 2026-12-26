import type { JoinableProfile } from '../components/JoinProfilePicker';
import type { CompleteMyProfilesResult } from '../hooks/useCompleteMyProfiles';
import { buildManualCampaignFields } from '../hooks/useCreateCampaignSubmit';
import type { CreateCampaignInput } from '../hooks/useCreateCampaignSubmit';
import { dateToISO } from '../lib/date-utils';
import { rosterStateLabel } from '../lib/sellerReport';
import type { GqlGetUnitCampaignJoinContextQuery, GqlGetUnitCampaignJoinInfoQuery, GqlJoinUnitCampaignMutation, GqlListJoinCampaignsByProfileQuery } from '../types/graphql-generated';

export interface JoinedNotice {
  campaignName: string;
  status: string;
  unitCampaignId: string;
  profileId: string;
}

export type JoinPreview = NonNullable<GqlGetUnitCampaignJoinInfoQuery['unitCampaignJoinInfo']>;

export type ScoutCampaign = GqlListJoinCampaignsByProfileQuery['listCampaignsByProfile']['campaigns'][number];

export interface NewCampaignDraft {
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

export function draftFromPreview(preview: JoinPreview): NewCampaignDraft {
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

export function readPreview(data: GqlGetUnitCampaignJoinInfoQuery | undefined): JoinPreview | null {
  return data?.unitCampaignJoinInfo ?? null;
}

export function readLookupError(error: unknown): string | null {
  if (!error) return null;
  return (error as Error).message || 'That code does not match an open campaign.';
}

export function isWaitingForInitialProfiles(
  profilesQuery: { loading: boolean; data?: unknown },
  allProfiles: Pick<CompleteMyProfilesResult, 'loadingRest' | 'hasCompletePages'>,
): boolean {
  return (profilesQuery.loading && !profilesQuery.data) || (allProfiles.loadingRest && !allProfiles.hasCompletePages);
}

export function shouldShowProfileCard(firstPageFailed: boolean, profileCount: number): boolean {
  return !firstPageFailed || profileCount > 0;
}

export type JoinContext = NonNullable<GqlGetUnitCampaignJoinContextQuery['unitCampaignJoinContext']>;

export function contextReadyCatalogId(joinContext: JoinContext | null, contextError: unknown): string {
  return joinContext && !contextError ? joinContext.catalogId : '';
}

export function contextReadyUnitCampaignId(joinContext: JoinContext | null, contextError: unknown): string {
  return joinContext && !contextError ? joinContext.unitCampaignId : '';
}

export function activeProfileForCampaigns(
  hasListedCampaign: boolean,
  joined: JoinedNotice | null,
  profileId: string,
): string {
  return hasListedCampaign && !joined ? profileId : '';
}

export function profileCampaignId(profiles: JoinableProfile[], profileId: string): string | null {
  return profiles.find((profile) => profile.profileId === profileId)?.latestCampaign?.campaignId ?? null;
}

export interface ProfileCampaignsData {
  campaigns: ScoutCampaign[];
  loading: boolean;
  error: string | null;
  retryable: boolean;
}

export interface ProfileCampaignsState extends ProfileCampaignsData {
  retry: () => void;
}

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

export function resolveJoinBodyError(mutationError: string | null, contextError: unknown): string | null {
  if (mutationError) return mutationError;
  if (!contextError) return null;
  return readMutationError(contextError, 'Could not load the campaign details for this profile.');
}

export function joinFormState(input: {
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

export function draftValidationMessage(draft: NewCampaignDraft, validateDraft: () => string | null): string | null {
  if (!draft.campaignName.trim()) return 'Enter a campaign name before creating it.';
  return validateDraft();
}

export function readMutationError(cause: unknown, fallback: string): string {
  return cause instanceof Error && cause.message ? cause.message : fallback;
}

export function buildCreateInput(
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

export async function attemptJoin(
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

export async function createNewCampaign(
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

export function joinedMessage(notice: JoinedNotice): string {
  if (notice.status === 'ACTIVE') return `Joined ${notice.campaignName}. Your Unit admin can now add you to events.`;
  return `Your membership in ${notice.campaignName} is ${rosterStateLabel(notice.status).toLowerCase()}.`;
}

export function readMembership(result: { data?: GqlJoinUnitCampaignMutation | null }): {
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
