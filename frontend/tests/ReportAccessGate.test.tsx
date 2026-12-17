/**
 * The report screens' access gate (checklist §7.4.1).
 *
 * Every report screen hangs behind this one read, and the shapes it has to tell apart
 * are easy to collapse into each other: a campaign that is not the caller's, a campaign
 * that does not exist, a network that went away, and a URL pairing a Unit with a
 * campaign that is not part of it. Each is a different sentence, and two of them are
 * the same sentence on purpose — a tenant-isolating read does not say which of "not
 * yours" and "not there" it is refusing.
 */

import { describe, expect, it } from 'vitest';
import { StrictMode } from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloClient, ApolloLink, InMemoryCache, Observable, type FetchResult } from '@apollo/client';
import { MockLink } from '@apollo/client/testing';
import { GraphQLError } from 'graphql';
import { MockedProvider } from '@apollo/client/testing/react';
import { ApolloProvider } from '@apollo/client/react';
import { apolloClient } from '../src/lib/apollo';
import { ReportAccessGate } from '../src/components/ReportAccessGate';
import { GET_UNIT_CAMPAIGN } from '../src/lib/graphql';
import { campaignFixture } from './helpers/unitFixtures';

const UNIT_ID = 'UNIT-3149';
const CAMPAIGN_ID = 'UNITCAMP-fall';

const REFUSAL = 'This campaign is not yours, or it no longer exists.';

function read(data: unknown) {
  return { request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } }, result: { data } };
}

/** The resolver's refusal, in the shape AppSync's campaign guard answers with. */
const notFound: { request: { query: unknown; variables: Record<string, string> }; error: unknown } = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  error: graphqlError('NOT_FOUND', 'Unit not found'),
};

/** An Error carrying the GraphQL errors Apollo v3 shaped; v4's `CombinedGraphQLErrors` carries `.errors`. */
function graphqlError(code: string, message: string): unknown {
  const error = new Error(message) as Error & {
    graphQLErrors: Array<{ message: string; extensions: { code: string } }>;
  };
  error.graphQLErrors = [{ message, extensions: { code } }];
  return error;
}

/** A read that failed for a reason that is not about the caller at all. */
const resolverBlip = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  error: new GraphQLError('The campaign read timed out'),
};

/** A transport failure, in the shape Apollo v4 hands a screen: the fetch's own TypeError. */
const transportFailure = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  error: new TypeError('Failed to fetch'),
};

function campaignData(overrides: Record<string, unknown> = {}) {
  return { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID, ...overrides }) };
}

function renderGate(mocks: unknown[], unitId: string | undefined = UNIT_ID) {
  return render(
    <MockedProvider mocks={mocks as never}>
      <ReportAccessGate unitCampaignId={CAMPAIGN_ID} {...(unitId === undefined ? {} : { unitId })}>
        {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
      </ReportAccessGate>
    </MockedProvider>,
  );
}

describe('ReportAccessGate', () => {
  it('renders the report for a campaign the caller may read', async () => {
    renderGate([read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) })]);

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
  });

  it('keeps a report that is already on screen through a revalidation that failed', async () => {
    // `watchQuery` defaults to `cache-and-network` with `errorPolicy: 'all'`, so another
    // component refetching active queries delivers its failure beside the campaign the
    // gate is already holding. The report was assembled from data the reader asked for:
    // swapping it for an alert would drop their filters and any walk in flight, which is
    // the same reason the gate waits rather than blanks during a background reload.
    const client = new ApolloClient({
      link: new MockLink([read(campaignData()), resolverBlip] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      // What another component's `refetchQueries({ include: 'active' })` does to this
      // gate's own watchQuery: the same read, again, in the background.
      await client.reFetchObservableQueries(true);
    });

    expect(screen.getByTestId('gate-child')).toHaveTextContent('Report on');
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
  });

  it('replaces a rendered report when the campaign guard refuses it a second time', async () => {
    // The other half of the same moment: a failed refresh that says "not yours any more"
    // is a withdrawn grant, and a report that stays on screen after that is data the
    // caller is no longer entitled to see.
    const client = new ApolloClient({
      link: new MockLink([read(campaignData()), notFound] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('keeps refusing a campaign the guard refused as an error, when a later read fails on the wire', async () => {
    // The refusal this guard actually makes is a GraphQL error with no data beside it, not a
    // null field. A gate that records only `query.data` as the answer of record therefore
    // holds the campaign read before the refusal, and the next revalidation — which fails on
    // the wire and answers nothing — restores it. That is a withdrawn grant walking back in
    // through a network blip, with the cached report underneath it.
    const client = new ApolloClient({
      link: new MockLink([read(campaignData()), notFound, transportFailure] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();

    await act(async () => {
      // The blip after the refusal. It says nothing about who may read this campaign, so the
      // gate stands on the answer it has — which is the refusal, not the campaign before it.
      await client.reFetchObservableQueries(true);
    });

    await waitFor(() => expect(screen.getByText(REFUSAL)).toBeInTheDocument());
    expect(screen.queryByTestId('gate-child')).toBeNull();
  }, 60000);

  it('answers neither the campaign nor the refusal of a route the reader has left', async () => {
    // On the render that changes the route, the query still answers with the campaign — or
    // the guard's refusal — of the route before it, and neither is a verdict about the route
    // the reader just asked for. The gate is mounted per campaign so that result cannot be
    // spoken here: a new route says nothing until its own read has.
    const other = 'UNITCAMP-winter';
    const client = new ApolloClient({
      link: new MockLink([
        read(campaignData()),
        notFound,
        {
          request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: other } },
          result: { data: { unitCampaign: campaignFixture({ unitCampaignId: other, unitId: UNIT_ID }) } },
          delay: 4000,
        },
      ] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    const view = (campaignId: string) => (
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={campaignId} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>
    );
    const { rerender } = render(view(CAMPAIGN_ID));

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });
    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();

    rerender(view(other));

    // The route transition is not an answer: neither the report the reader left nor the
    // refusal beside it is this route's, and the gate says nothing until its read does.
    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.queryByText(REFUSAL)).toBeNull();
  }, 60000);

  it('speaks from a warm cache on a fresh mount, and keeps that answer when its first read fails', async () => {
    // Another component has already read this campaign: the cache holds it, and the mount's
    // own `cache-and-network` read starts from there. A gate that answers nothing while that
    // read is open spins over data the app already has — and loses it outright when the read
    // fails on the wire, which is the very thing the held answer exists to prevent.
    const client = new ApolloClient({
      link: new MockLink([read(campaignData()), { ...transportFailure, delay: 400 }] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    await client.query({ query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } });

    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(screen.getByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      // The mount's read settles: a wire failure, and nothing beside it.
      await new Promise((resolve) => setTimeout(resolve, 700));
    });

    expect(screen.getByTestId('gate-child')).toHaveTextContent('Report on');
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
  }, 60000);

  it('keeps the answer another component left when StrictMode mounts it twice', async () => {
    // The app renders under StrictMode (src/main.tsx), which tears an effect down and sets
    // it up again immediately after mount. A cleanup that removed the campaign this gate read
    // would take away the very answer it is answering from: the route would fall to a loading
    // state, ask for the campaign again, and be left with the failure behind it.
    const client = new ApolloClient({
      link: new MockLink([read(campaignData()), { ...transportFailure, delay: 400 }] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    await client.query({ query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } });

    render(
      <StrictMode>
        <ApolloProvider client={client}>
          <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
            {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
          </ReportAccessGate>
        </ApolloProvider>
      </StrictMode>,
    );

    expect(screen.getByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      // Past the tick a pending eviction waits for, while the gate is still mounted.
      await new Promise((resolve) => setTimeout(resolve, 700));
    });

    expect(screen.getByTestId('gate-child'), 'the remount cost the gate its answer').toHaveTextContent('Report on');
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
    expect(JSON.stringify(client.cache.extract()), 'the remount evicted the campaign').toContain(CAMPAIGN_ID);
  }, 60000);

  it('speaks a cached refusal on a fresh mount instead of waiting for the wire', async () => {
    // A cached "no such campaign" is an answer this route can give immediately, and a first
    // read that fails says nothing to take it away.
    const client = new ApolloClient({
      link: new MockLink([read({ unitCampaign: null }), { ...resolverBlip, delay: 400 }] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    await client.query({ query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } });

    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(screen.getByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 700));
    });

    expect(screen.getByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
  }, 60000);

  it('keeps refusing a campaign the guard refused beside the campaign it refused', async () => {
    // `errorPolicy: 'all'` lets a result carry the answer and the guard's refusal together,
    // which is the shape the cache-and-network read produces when the server refuses a
    // campaign it had already handed over. A gate that records the campaign half of that
    // result has forgotten the refusal, and the next wire failure restores a report the
    // caller has just been told is not theirs.
    let calls = 0;
    const link = new ApolloLink(() => {
      calls += 1;
      return new Observable<FetchResult>((observer) => {
        if (calls === 1) {
          observer.next({ data: campaignData() });
          observer.complete();
          return;
        }
        if (calls === 2) {
          observer.next({
            data: campaignData(),
            errors: [new GraphQLError('Unit not found', { extensions: { code: 'NOT_FOUND' } })],
          });
          observer.complete();
          return;
        }
        observer.error(new TypeError('Failed to fetch'));
      });
    });
    const client = new ApolloClient({
      link,
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();

    await act(async () => {
      // The blip after the refusal says nothing about who may read this campaign, so the
      // gate stands on the answer it has — which is the refusal, not the campaign that came
      // back beside it.
      await client.reFetchObservableQueries(true);
    });

    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.getByText(REFUSAL)).toBeInTheDocument();
  }, 60000);

  it('keeps refusing a withdrawn campaign while the next read runs from cache', async () => {
    // `cache-and-network` starts a revalidation from the cache copy, so the withdrawn
    // campaign is on screen again beside `loading: true` before the network says anything.
    // A gate that reads that as an answer shows the refused report for the length of the
    // read — and records the campaign it was told to refuse, which restores the report for
    // good when the read then fails on the wire.
    const client = new ApolloClient({
      link: new MockLink([read(campaignData()), notFound, { ...transportFailure, delay: 500 }] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();

    await act(async () => {
      // The read after the refusal, opened but not answered: the cache still holds the
      // campaign the guard refused, and that copy is not a fresh answer.
      void client.reFetchObservableQueries(true);
    });
    await new Promise((resolve) => setTimeout(resolve, 200));

    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.getByText(REFUSAL)).toBeInTheDocument();
    await act(async () => {
      // Past the delay the read was carrying: it failed on the wire, and the answer of
      // record is still the refusal.
      await new Promise((resolve) => setTimeout(resolve, 700));
    });
    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.getByText(REFUSAL)).toBeInTheDocument();
  }, 60000);

  it('renders an answer that names a campaign beside an error, rather than an older refusal', async () => {
    // The other direction of the same calculation: a read that came back with a campaign and
    // an error beside it (a partial answer) is that campaign. A refusal remembered from an
    // earlier read must not outvote an answer that is standing in front of it.
    const client = new ApolloClient({
      link: new MockLink([read({ unitCampaign: null }), read(campaignData()), resolverBlip] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    // The campaign came back: the grant is there again, and the earlier refusal is history.
    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
  }, 60000);

  it('keeps refusing a campaign that answered it is not there, while a later read is open', async () => {
    // `data: undefined` and `data.unitCampaign: null` are different answers, and the gate
    // may stand on what it held only for the first of them: a read that answered "no such
    // campaign" refused this caller, and a background read coming back with that cached
    // answer beside a loading flag must not resurrect the campaign from before it.
    const client = new ApolloClient({
      link: new MockLink([
        read(campaignData()),
        read({ unitCampaign: null }),
        // And then the wire blips over that cached refusal: the gate holds nothing but a
        // "not there" answer, so a held campaign must not return on the strength of the
        // read that was held before it.
      ] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    // The held campaign does not come back because a later read failed: the read that
    // failed sits beside a cached "not there", and that answer is the gate's own.
    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });
    await waitFor(() => expect(screen.getByText(REFUSAL)).toBeInTheDocument());
    expect(screen.queryByTestId('gate-child')).toBeNull();
  }, 60000);

  it('treats a route that names no Unit as naming nothing, not as a different Unit', async () => {
    // `useParams` answers `''` for a parameter the route does not carry. Comparing that
    // with the campaign's own Unit would refuse every campaign on the Unit-less routes
    // with "not part of that Unit" — a scope error for a scope the URL never claimed.
    renderGate([read(campaignData({ unitId: 'UNIT-OTHER' }))], '');

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
  });

  it('keeps refusing a mismatched URL when a background revalidation fails', async () => {
    // A held campaign is not a license to render: the wire blipping says nothing about
    // whether the scope the reader asked for is a consistent one, and campaign A's figures
    // with Unit B's lead figure is exactly what SCOPE_MISMATCH stops.
    const client = new ApolloClient({
      link: new MockLink([read(campaignData({ unitId: 'UNIT-OTHER' })), resolverBlip] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByText(/not part of that Unit/)).toBeInTheDocument();
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    expect(screen.getByText(/not part of that Unit/)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('honours a campaign that answers null a second time, whatever it held before', async () => {
    // A withdrawn or deleted campaign is a refusal, not a stale copy of the report that
    // used to read it.
    const client = new ApolloClient({
      link: new MockLink([read(campaignData()), read({ unitCampaign: null })] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('never carries the previous campaign onto a route asking for a different one', async () => {
    // The held campaign belongs to the campaign it names, not to whichever route was on
    // screen when it was read. Moving to another campaign whose read then fails is a
    // failure to report on, not the old campaign's report under a new address.
    const otherId = 'UNITCAMP-spring';
    const client = new ApolloClient({
      link: new MockLink([
        read(campaignData()),
        {
          request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: otherId } },
          error: new TypeError('Failed to fetch'),
        },
      ] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    const rendered = render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    rendered.rerender(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={otherId} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">Report on {campaign.campaignName}</div>}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('report-gate-failure')).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('shows a failed read that is neither a refusal nor a transport failure in the server’s own words', async () => {
    // A resolver error that is not the campaign guard has something worth saying, and the
    // gate's transport sentence would hide it. Only the guard's refusal codes are rewritten.
    renderGate([{ ...notFound, error: graphqlError('INTERNAL_SERVER_ERROR', 'The campaign read timed out') }]);

    const failure = await screen.findByTestId('report-gate-failure');
    expect(failure.textContent).toContain('The campaign read timed out');
  });

  it('refuses a campaign that is null, in the gate’s own words', async () => {
    renderGate([read({ unitCampaign: null })]);

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('answers the resolver’s NOT_FOUND with the gate’s sentence, not the server’s', async () => {
    // `unitCampaign` goes through the campaign admin guard, which raises NOT_FOUND —
    // "Unit Campaign not found" or "Unit not found" depending on which half is missing.
    // That distinction is exactly what must not reach a caller probing someone else's
    // tenant, and the screen tests that only mocked a null campaign would never see it.
    renderGate([notFound]);

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByText('Unit not found')).toBeNull();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('says a transport failure is a transport failure, and offers the same read again', async () => {
    renderGate([
      transportFailure,
      read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
    ]);

    const alert = await screen.findByTestId('report-gate-failure');
    expect(alert.textContent).toContain('This campaign could not be loaded, so there is nothing to report on yet.');
    // The server's transport wording is not a sentence an operator can act on.
    expect(alert.textContent).not.toContain('Failed to fetch');

    await userEvent.click(screen.getByTestId('report-gate-retry'));

    expect(await screen.findByTestId('gate-child')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('report-gate-failure')).toBeNull());
  });

  it('refuses a URL that pairs a Unit with a campaign that is not part of it', async () => {
    // The pages take `unitId` from the same URL and build a figure basis and back links
    // from it, so a campaign reached under the wrong Unit would report campaign A's
    // numbers with Unit B's lead figure — a wrong figure, not a wrong link.
    renderGate(
      [read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: 'UNIT-9999' }) })],
      UNIT_ID,
    );

    expect(await screen.findByText(/not part of that Unit/)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('keeps the report on screen while the campaign is being revalidated', async () => {
    // `watchQuery` defaults to cache-and-network, so a background revalidation reports
    // `loading` with usable data in hand. Guarding on `loading` alone would unmount the
    // report — its filters and any walk in flight — on every navigation into it.
    const mocks = [
      read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      { ...transportFailure, request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } } },
    ];
    render(
      <MockedProvider mocks={mocks as never}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-child">{campaign.campaignName}</div>}
        </ReportAccessGate>
      </MockedProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toBeInTheDocument();
    // The first mocked answer arrived; nothing in this gate asks again on its own, and a
    // failed revalidation with data held must not replace the report with an alert.
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
  });
});
