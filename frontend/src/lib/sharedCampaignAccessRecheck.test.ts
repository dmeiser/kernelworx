import { describe, it, expect } from 'vitest';
import { ApolloClient, InMemoryCache } from '@apollo/client';
import { MockLink, type MockedResponse } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { apolloClient } from './apollo';
import {
  GET_CAMPAIGN_ACCESS,
  GET_PROFILE_ACCESS,
  assertSharedCampaignScoutsReadable,
  assertSharedCampaignsReadable,
} from './sharedCampaignAccessRecheck';
import { SharedCampaignAccessRevokedError } from './sharedCampaignReportLoader';

function clientFor(
  query: typeof GET_CAMPAIGN_ACCESS | typeof GET_PROFILE_ACCESS,
  variables: Record<string, string>,
  outcome: Pick<MockedResponse, 'result' | 'error'>,
): ApolloClient {
  const link = new MockLink([
    {
      request: { query, variables },
      ...outcome,
    },
  ]);
  return new ApolloClient({
    link,
    cache: new InMemoryCache(),
    defaultOptions: apolloClient.defaultOptions,
  });
}

function gqlErrorsResult(message: string, code: string): Pick<MockedResponse, 'result'> {
  return { result: { errors: [new GraphQLError(message, { extensions: { errorCode: code } })] } };
}

const CAMPAIGNS = [{ campaignId: 'CAMPAIGN#one', profileId: 'PROFILE#ana' }];

describe('shared campaign access recheck error policy', () => {
  it.each([
    ['INTERNAL_ERROR', 'Campaign service unavailable'],
    ['RESOURCE_BUSY', 'DynamoDB throughput busy'],
  ])('rethrows %s from getCampaign instead of reporting access revoked', async (code, message) => {
    const client = clientFor(GET_CAMPAIGN_ACCESS, { campaignId: 'CAMPAIGN#one' }, gqlErrorsResult(message, code));

    const failure = await assertSharedCampaignsReadable(client, CAMPAIGNS).catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(Error);
    expect(failure).not.toBeInstanceOf(SharedCampaignAccessRevokedError);
    expect((failure as Error).message).toContain(message);
  });

  it('rethrows a network error from getCampaign instead of reporting access revoked', async () => {
    const networkError = new Error('Network request failed');
    const client = clientFor(GET_CAMPAIGN_ACCESS, { campaignId: 'CAMPAIGN#one' }, { error: networkError });

    await expect(assertSharedCampaignsReadable(client, CAMPAIGNS)).rejects.toBe(networkError);
  });

  it.each([
    ['INTERNAL_ERROR', 'Profile service unavailable'],
    ['RESOURCE_BUSY', 'Profile share lookup busy'],
  ])('rethrows %s from getProfile instead of reporting access revoked', async (code, message) => {
    const client = clientFor(GET_PROFILE_ACCESS, { profileId: 'PROFILE#ana' }, gqlErrorsResult(message, code));

    const failure = await assertSharedCampaignScoutsReadable(client, ['PROFILE#ana']).catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(Error);
    expect(failure).not.toBeInstanceOf(SharedCampaignAccessRevokedError);
    expect((failure as Error).message).toContain(message);
  });

  it('rethrows a network error from getProfile instead of reporting access revoked', async () => {
    const networkError = new Error('Network request failed');
    const client = clientFor(GET_PROFILE_ACCESS, { profileId: 'PROFILE#ana' }, { error: networkError });

    await expect(assertSharedCampaignScoutsReadable(client, ['PROFILE#ana'])).rejects.toBe(networkError);
  });

  it.each(['FORBIDDEN', 'UNAUTHORIZED', 'UNAUTHENTICATED'])(
    'still treats %s from getCampaign as revoked access',
    async (code) => {
      const client = clientFor(GET_CAMPAIGN_ACCESS, { campaignId: 'CAMPAIGN#one' }, gqlErrorsResult('Denied', code));

      await expect(assertSharedCampaignsReadable(client, CAMPAIGNS)).rejects.toMatchObject({
        name: 'SharedCampaignAccessRevokedError',
        revokedProfileIds: ['PROFILE#ana'],
      });
    },
  );

  it.each(['NOT_FOUND', 'PROFILE_NOT_FOUND'])('still treats %s from getProfile as revoked access', async (code) => {
    const client = clientFor(GET_PROFILE_ACCESS, { profileId: 'PROFILE#ana' }, gqlErrorsResult('Missing', code));

    await expect(assertSharedCampaignScoutsReadable(client, ['PROFILE#ana'])).rejects.toBeInstanceOf(
      SharedCampaignAccessRevokedError,
    );
  });

  it('still treats a null getProfile result as revoked access', async () => {
    const client = clientFor(
      GET_PROFILE_ACCESS,
      { profileId: 'PROFILE#ana' },
      {
        result: { data: { getProfile: null } },
      },
    );

    await expect(assertSharedCampaignScoutsReadable(client, ['PROFILE#ana'])).rejects.toBeInstanceOf(
      SharedCampaignAccessRevokedError,
    );
  });

  it('resolves when the probes return the campaign and profile ids', async () => {
    const campaignClient = clientFor(
      GET_CAMPAIGN_ACCESS,
      { campaignId: 'CAMPAIGN#one' },
      {
        result: { data: { getCampaign: { __typename: 'Campaign', campaignId: 'CAMPAIGN#one' } } },
      },
    );
    const profileClient = clientFor(
      GET_PROFILE_ACCESS,
      { profileId: 'PROFILE#ana' },
      {
        result: { data: { getProfile: { __typename: 'Profile', profileId: 'PROFILE#ana' } } },
      },
    );

    await expect(assertSharedCampaignsReadable(campaignClient, CAMPAIGNS)).resolves.toBeUndefined();
    await expect(assertSharedCampaignScoutsReadable(profileClient, ['PROFILE#ana'])).resolves.toBeUndefined();
  });
});
