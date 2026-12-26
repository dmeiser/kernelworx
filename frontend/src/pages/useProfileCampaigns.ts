import { useEffect, useState } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { LIST_JOIN_CAMPAIGNS_BY_PROFILE } from '../lib/graphql';
import { drainTokenConnection, TokenPageLimitError } from '../lib/tokenConnection';
import { isRetryableReportError, ReportLoadError } from '../lib/reportLoader';

import type { ProfileCampaignsData, ProfileCampaignsState, ScoutCampaign } from './unitCampaignJoinModel';

const CAMPAIGNS_PAGE_LIMIT = 100;

const MAX_CAMPAIGN_PAGES = 20;

const LOAD_CAMPAIGNS_ERROR_MESSAGE = 'Could not load all campaigns for this Scout.';

const STALLED_CURSOR_ERROR_MESSAGE =
  'Campaign pagination repeated a page; not all campaigns could be loaded for this Scout.';

const PAGE_CAP_ERROR_MESSAGE = 'This Scout has more campaigns than can be listed here; not all campaigns could be loaded.';

class NonRetryableCampaignLoadError extends Error {}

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

export function resolveCampaignSelection(input: {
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

export function useProfileCampaigns(profileId: string): ProfileCampaignsState {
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

export function campaignOptionLabel(campaign: ScoutCampaign): string {
  const base = `${campaign.campaignName} (${campaign.campaignYear})${catalogNameSuffix(campaign)}`;
  const joined = campaign.unitCampaignId ? ' · already joined' : '';
  const active = campaign.isActive ? '' : ' · inactive';
  return `${base}${joined}${active}`;
}

export function campaignHelperText(loading: boolean, campaignCount: number): string {
  if (loading) return 'Loading campaigns for this Scout…';
  if (campaignCount === 0) return 'No campaigns found for this Scout.';
  return 'Choose the Scout campaign with the matching catalog to join.';
}

export function selectedCampaignValue(value: string, campaigns: ScoutCampaign[]): string {
  return campaigns.some((campaign) => campaign.campaignId === value) ? value : '';
}

export function isCampaignOptionDisabled(campaign: ScoutCampaign, requiredCatalogId: string): boolean {
  return !campaign.isActive || !catalogMatches(campaign, requiredCatalogId);
}
