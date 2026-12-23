import { describe, it, expect } from 'vitest';
import { ApolloClient, InMemoryCache } from '@apollo/client';
import { MockLink } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { apolloClient } from '../../src/lib/apollo';
import {
  GET_SHOW_AND_SELL,
  GET_SIGNUP_CALENDAR_DATA,
  LIST_CAMPAIGNS_BY_PROFILE,
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  MY_SCOUT_CUSTODY,
  MY_SCOUT_CUSTODY_SCOPES,
} from '../../src/lib/graphql';
import { readOwnProfiles, readProfileCampaigns } from '../../src/lib/scoutScopes';
import { custodyScopeRows, custodyOf } from '../../src/pages/ScoutReportPage';
import { readRecord } from '../../src/pages/ShowSellReportPage';
import { readCalendarData } from '../../src/components/showSell/SignupWorkBoard';
import { readInvite } from '../../src/pages/ShowSellOpportunitiesPage';
import { loadSharedProfilesWithErrorHandling } from '../../src/pages/ScoutsPage';
import type { MyProfile } from '../../src/lib/myProfiles';
import type { GqlListMyProfilesQuery, GqlShowAndSellSignupFieldsFragment } from '../../src/types/graphql-generated';

describe('imperative client.query under errorPolicy "all"', () => {
  // apolloClient.defaultOptions runs every imperative query under errorPolicy 'all',
  // so a failed query resolves to { data: undefined, error } instead of rejecting.
  // These helpers must check result.error and throw, or the failure silently
  // resolves to an empty page / malformed page / deleted-record classification.
  // The errorPolicy:'none' per-call override makes the query itself reject, so the
  // helper's promise rejects and the GraphQL error (with its error code) surfaces.

  async function assertRejected(
    fn: () => Promise<unknown>,
    message: string,
    code: string,
  ): Promise<void> {
    try {
      await fn();
      expect.fail('the helper should have rejected');
    } catch (error) {
      const err = error as any;
      expect(err).toBeInstanceOf(Error);
      expect(err.message).toContain(message);
      const codes = err.errors?.map((row: any) => row.extensions?.errorCode);
      expect(codes).toContain(code);
    }
  }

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

    await assertRejected(() => readOwnProfiles(client, firstPage), 'Scout profile service is down', 'INTERNAL_ERROR');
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

    await assertRejected(() => readProfileCampaigns(client, 'PROFILE#ana'), 'Scout campaign service is down', 'INTERNAL_ERROR');
  });

  it('custodyScopeRows rejects on a failed MY_SCOUT_CUSTODY_SCOPES query instead of answering an empty scope page', async () => {
    const link = new MockLink([
      {
        request: { query: MY_SCOUT_CUSTODY_SCOPES, variables: { profileId: 'PROFILE#ana' } },
        result: {
          errors: [new GraphQLError('Scout custody scope service is down', { extensions: { errorCode: 'INTERNAL_ERROR' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await assertRejected(() => custodyScopeRows(client, 'PROFILE#ana', new AbortController().signal), 'Scout custody scope service is down', 'INTERNAL_ERROR');
  });

  it('custodyOf rejects on a failed MY_SCOUT_CUSTODY query instead of answering empty custody stock', async () => {
    const link = new MockLink([
      {
        request: { query: MY_SCOUT_CUSTODY, variables: { profileId: 'PROFILE#ana', unitCampaignId: 'UNIT#one' } },
        result: {
          errors: [new GraphQLError('Scout custody service is down', { extensions: { errorCode: 'RESOURCE_BUSY' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await assertRejected(() => custodyOf(client, { profileId: 'PROFILE#ana', unitCampaignId: 'UNIT#one' }, new AbortController().signal), 'Scout custody service is down', 'RESOURCE_BUSY');
  });

  it('readRecord rejects on a failed GET_SHOW_AND_SELL query instead of classing a deleted event', async () => {
    const link = new MockLink([
      {
        request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: 'SHOW#one' } },
        result: {
          errors: [new GraphQLError('Show & Sell event service is down', { extensions: { errorCode: 'INTERNAL_ERROR' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await assertRejected(() => readRecord(client, GET_SHOW_AND_SELL, { showAndSellId: 'SHOW#one' }, 'showAndSell', new AbortController().signal), 'Show & Sell event service is down', 'INTERNAL_ERROR');
  });

  it('readCalendarData throws the GraphQL error with its error code instead of the generic no-calendar error', async () => {
    const signup = {
      __typename: 'ShowAndSellSignup',
      showAndSellId: 'SHOW#one',
      slotId: 'SLOT#1',
      profileId: 'PROFILE#ana',
      unitCampaignId: 'UNIT#one',
      campaignId: 'CAMPAIGN#one',
      status: 'ACTIVE',
      actualMinutes: 0,
      signedUpByAccountId: 'ACCOUNT#1',
      version: 1,
    } as GqlShowAndSellSignupFieldsFragment;

    const link = new MockLink([
      {
        request: { query: GET_SIGNUP_CALENDAR_DATA, variables: { showAndSellId: 'SHOW#one', slotId: 'SLOT#1', profileId: 'PROFILE#ana' } },
        result: {
          errors: [new GraphQLError('Show & Sell calendar service is down', { extensions: { errorCode: 'FORBIDDEN' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await assertRejected(() => readCalendarData(client, signup), 'Show & Sell calendar service is down', 'FORBIDDEN');
  });

  it('readInvite throws the GraphQL error with its error code instead of the generic no-calendar error', async () => {
    const link = new MockLink([
      {
        request: { query: GET_SIGNUP_CALENDAR_DATA, variables: { showAndSellId: 'SHOW#one', slotId: 'SLOT#1', profileId: 'PROFILE#ana' } },
        result: {
          errors: [new GraphQLError('Show & Sell calendar service is down', { extensions: { errorCode: 'FORBIDDEN' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    await assertRejected(() => readInvite(client, 'SHOW#one', 'SLOT#1', 'PROFILE#ana'), 'Show & Sell calendar service is down', 'FORBIDDEN');
  });

  it('loadSharedProfilesWithErrorHandling surfaces the GraphQL error instead of answering an empty shared-profile page', async () => {
    const link = new MockLink([
      {
        request: { query: LIST_MY_SHARES, variables: {} },
        result: {
          errors: [new GraphQLError('Scout share service is down', { extensions: { errorCode: 'INTERNAL_ERROR' } })],
        },
      },
    ]);

    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });

    let capturedError: Error | null = null;
    let capturedLoaded = false;

    await loadSharedProfilesWithErrorHandling(
      client,
      LIST_MY_SHARES,
      (_profiles: MyProfile[]) => {
        /* profiles are not asserted; the error path replaces them */
      },
      (loaded: boolean) => {
        capturedLoaded = loaded;
      },
      (error: Error | null) => {
        capturedError = error;
      },
      (_loading: boolean) => {
        /* loading is not asserted */
      },
    );

    const capturedErr = capturedError as any;
    expect(capturedErr).toBeInstanceOf(Error);
    expect(capturedErr.message).toContain('Scout share service is down');
    expect(capturedLoaded).toBe(false);
  });
});
