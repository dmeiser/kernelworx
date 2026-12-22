import { describe, it, expect } from 'vitest';
import { ApolloClient, InMemoryCache } from '@apollo/client';
import { MockLink } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { apolloClient } from '../../src/lib/apollo';
import { LIST_CAMPAIGNS_BY_PROFILE, LIST_MY_PROFILES } from '../../src/lib/graphql';
import {
  GET_CAMPAIGN_ACCESS,
  GET_PROFILE_ACCESS,
  assertLegacyCampaignsReadable,
  assertLegacyScoutsReadable,
} from '../../src/lib/legacyCampaignRecheck';
import { readOwnProfiles, readProfileCampaigns } from '../../src/lib/scoutScopes';
import type { GqlListMyProfilesQuery } from '../../src/types/graphql-generated';

describe('imperative client.query under errorPolicy "all"', () => {
  // apolloClient.defaultOptions runs every imperative query under errorPolicy 'all',
  // so a failed query resolves to { data: undefined, error } instead of rejecting.
  // These helpers must check result.error and throw, or the failure silently
  // resolves to an empty page / malformed page / revoked-access classification.

  it('readOwnProfiles throws the GraphQL error instead of answering an empty page', async () => {
    const firstPage = {
      __typename: 'Query',
      listMyProfiles: {
        __typename: 'SellerProfileConnection',
        profiles: [],
        nextToken: 'page-2',
      },
    } as GqlListMyProfilesQuery;

    const link = new MockLink([
      {
        request: { query: LIST_MY_PROFILES, variables: { limit: 100, nextToken: 'page-2' } },
        result: {
          errors: [new GraphQLError('Scout profile service is down', { extensions: { errorCode: 'INTERNAL_ERROR' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await expect(readOwnProfiles(client, firstPage)).rejects.toThrow('Scout profile service is down');
  });

  it('readProfileCampaigns throws the GraphQL error instead of answering a malformed page', async () => {
    const link = new MockLink([
      {
        request: { query: LIST_CAMPAIGNS_BY_PROFILE, variables: { profileId: 'PROFILE#ana', limit: 100, nextToken: null } },
        result: {
          errors: [new GraphQLError('Scout campaign service is down', { extensions: { errorCode: 'INTERNAL_ERROR' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await expect(readProfileCampaigns(client, 'PROFILE#ana')).rejects.toThrow('Scout campaign service is down');
  });

  it('assertLegacyCampaignsReadable throws the GraphQL error rather than classing a failed recheck as revoked', async () => {
    const link = new MockLink([
      {
        request: { query: GET_CAMPAIGN_ACCESS, variables: { campaignId: 'CAMPAIGN#pack' } },
        result: {
          errors: [new GraphQLError('Scout access recheck failed', { extensions: { errorCode: 'FORBIDDEN' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await expect(assertLegacyCampaignsReadable(client, [{ campaignId: 'CAMPAIGN#pack', profileId: 'PROFILE#ana' }])).rejects.toThrow(
      'Scout access recheck failed',
    );
  });

  it('assertLegacyScoutsReadable throws the GraphQL error rather than classing a failed recheck as revoked', async () => {
    const link = new MockLink([
      {
        request: { query: GET_PROFILE_ACCESS, variables: { profileId: 'PROFILE#ana' } },
        result: {
          errors: [new GraphQLError('Scout profile recheck failed', { extensions: { errorCode: 'FORBIDDEN' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await expect(assertLegacyScoutsReadable(client, ['PROFILE#ana'])).rejects.toThrow('Scout profile recheck failed');
  });
});