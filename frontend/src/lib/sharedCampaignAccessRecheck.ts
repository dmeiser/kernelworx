/**
 * A consistent, pre-publish access recheck for legacy reports (`WEB-MIG-01`, `WEB-MIG-02`).
 *
 * The deployed `listCampaignsByProfile` and `listOrdersByCampaign` resolvers answer
 * `{ items: [], nextToken: null }` when authorization fails, and `listMyShares`
 * queries the eventually consistent `targetAccountId-index`. A share revoked after
 * page one would therefore look like the end of a page-size-multiple walk, or stay
 * visible in the share index long after the revoke landed.
 *
 * `getCampaign` runs the existing strongly consistent share `GetItem`
 * (`check_profile_read_auth_fn.js`) and answers `getCampaign: null` when access is
 * gone. Re-reading every campaign the report is about to publish through that
 * field — selecting only `campaignId`, with `no-cache`, so Apollo cannot answer
 * from a pre-revoke cache — turns a revoked or failed recheck into a failed load
 * rather than a published prefix.
 */

import { gql, type ApolloClient } from '@apollo/client';
import { isAuthError, isForbiddenError, isNotFoundError } from './api-utils';
import { abortContext, mapBounded } from './reportLoader';
import { SharedCampaignAccessRevokedError, type SharedCampaignRow } from './sharedCampaignReportLoader';

/** The minimal access probe: the same `getCampaign` authorization, without the catalog payload. */
export const GET_CAMPAIGN_ACCESS = gql`
  query GetCampaignAccess($campaignId: ID!) {
    getCampaign(campaignId: $campaignId) {
      campaignId
    }
  }
`;

/** The minimal Scout probe: `getProfile` runs the same strongly consistent share check and answers null on denial. */
export const GET_PROFILE_ACCESS = gql`
  query GetProfileAccess($profileId: ID!) {
    getProfile(profileId: $profileId) {
      profileId
    }
  }
`;

/** The minimum campaign identity a recheck needs to name a revoked owner. */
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

/**
 * Verify every campaign through `getCampaign` before any report row is published.
 * Any revoked campaign — or a failed recheck read — fails the load closed.
 */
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

/**
 * Verify every attempted Scout through `getProfile` before publishing the unit
 * report — including a revoked Scout whose campaign read answered an empty page.
 */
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
