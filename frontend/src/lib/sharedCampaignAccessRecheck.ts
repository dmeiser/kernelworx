import { gql, type ApolloClient } from '@apollo/client';
import { isAuthError, isForbiddenError, isNotFoundError } from './api-utils';
import { abortContext, mapBounded } from './reportLoader';
import { SharedCampaignAccessRevokedError, type SharedCampaignRow } from './sharedCampaignReportLoader';

export const GET_CAMPAIGN_ACCESS = gql`
  query GetCampaignAccess($campaignId: ID!) {
    getCampaign(campaignId: $campaignId) {
      campaignId
    }
  }
`;

export const GET_PROFILE_ACCESS = gql`
  query GetProfileAccess($profileId: ID!) {
    getProfile(profileId: $profileId) {
      profileId
    }
  }
`;

export type RecheckCampaign = Pick<SharedCampaignRow, 'campaignId' | 'profileId'>;

function isRevokedAccessError(error: unknown): boolean {
  return isAuthError(error) || isForbiddenError(error) || isNotFoundError(error);
}

async function isCampaignReadable(client: ApolloClient, campaignId: string, signal?: AbortSignal): Promise<boolean> {
  const result = await client.query<{ getCampaign: { campaignId: string } | null }>({
    query: GET_CAMPAIGN_ACCESS,
    variables: { campaignId },
    fetchPolicy: 'no-cache',
    context: abortContext(signal),
  });
  if (result.error && !isRevokedAccessError(result.error)) throw result.error;
  return Boolean(result.data?.getCampaign?.campaignId);
}

// List resolvers return empty on denial and listMyShares is GSI-backed; re-read via strongly consistent no-cache probes.
export async function assertSharedCampaignsReadable(
  client: ApolloClient,
  campaigns: readonly RecheckCampaign[],
  signal?: AbortSignal,
): Promise<void> {
  const byId = new Map(campaigns.map((campaign) => [campaign.campaignId, campaign.profileId || campaign.campaignId]));
  const revoked = await mapBounded(
    [...byId.keys()],
    async (campaignId) =>
      (await isCampaignReadable(client, campaignId, signal)) ? [] : [byId.get(campaignId) ?? campaignId],
    { signal },
  );
  if (revoked.length > 0) throw new SharedCampaignAccessRevokedError([...new Set(revoked)]);
}

export async function assertSharedCampaignScoutsReadable(
  client: ApolloClient,
  profileIds: readonly string[],
  signal?: AbortSignal,
): Promise<void> {
  const revoked = await mapBounded(
    [...new Set(profileIds)],
    async (profileId) => ((await isProfileReadable(client, profileId, signal)) ? [] : [profileId]),
    { signal },
  );
  if (revoked.length > 0) throw new SharedCampaignAccessRevokedError([...new Set(revoked)]);
}

async function isProfileReadable(client: ApolloClient, profileId: string, signal?: AbortSignal): Promise<boolean> {
  const result = await client.query<{ getProfile: { profileId: string } | null }>({
    query: GET_PROFILE_ACCESS,
    variables: { profileId },
    fetchPolicy: 'no-cache',
    context: abortContext(signal),
  });
  if (result.error && !isRevokedAccessError(result.error)) throw result.error;
  return Boolean(result.data?.getProfile?.profileId);
}
