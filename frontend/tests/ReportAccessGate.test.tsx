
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

const notFound: { request: { query: unknown; variables: Record<string, string> }; error: unknown } = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  error: graphqlError('NOT_FOUND', 'Unit not found'),
};

function graphqlError(code: string, message: string): unknown {
  const error = new Error(message) as Error & {
    graphQLErrors: Array<{ message: string; extensions: { code: string } }>;
  };
  error.graphQLErrors = [{ message, extensions: { code } }];
  return error;
}

function appSyncError(errorType: string, message: string): unknown {
  const error = new Error(message) as Error & {
    errors: Array<{ message: string; errorType: string }>;
  };
  error.errors = [{ message, errorType }];
  return error;
}

const appSyncUnauthorized = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  error: appSyncError('Unauthorized', 'Not Authorized to access unitCampaign on type Query'),
};

const resolverBlip = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  error: new GraphQLError('The campaign read timed out'),
};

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
      await client.reFetchObservableQueries(true);
    });

    expect(screen.getByTestId('gate-child')).toHaveTextContent('Report on');
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
  });

  it('replaces a rendered report when the campaign guard refuses it a second time', async () => {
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

  it('replaces a rendered report and its download controls on AppSync Unauthorized', async () => {
    const client = new ApolloClient({
      link: new MockLink([read(campaignData()), appSyncUnauthorized, transportFailure] as never),
      cache: new InMemoryCache(),
      defaultOptions: apolloClient.defaultOptions,
    });
    render(
      <ApolloProvider client={client}>
        <ReportAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => (
            <div data-testid="gate-child">
              Report on {campaign.campaignName}
              <button type="button" data-testid="report-download">
                Download CSV
              </button>
            </div>
          )}
        </ReportAccessGate>
      </ApolloProvider>,
    );

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
    expect(screen.getByTestId('report-download')).toBeInTheDocument();

    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.queryByTestId('report-download')).toBeNull();
    expect(screen.queryByText(/Not Authorized/)).toBeNull();

    await act(async () => {
      await client.reFetchObservableQueries(true);
    });

    await waitFor(() => expect(screen.getByText(REFUSAL)).toBeInTheDocument());
    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.queryByTestId('report-download')).toBeNull();
  }, 60000);

  it('refuses a cold read on AppSync Unauthorized without showing server wording', async () => {
    renderGate([appSyncUnauthorized]);

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
    expect(screen.queryByText(/Not Authorized/)).toBeNull();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('matches mixed-case structured refusal codes', async () => {
    renderGate([
      {
        request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
        error: graphqlError('Forbidden', 'Access denied'),
      },
    ]);

    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
    expect(screen.queryByText('Access denied')).toBeNull();
  });

  it('keeps refusing a campaign the guard refused as an error, when a later read fails on the wire', async () => {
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
      await client.reFetchObservableQueries(true);
    });

    await waitFor(() => expect(screen.getByText(REFUSAL)).toBeInTheDocument());
    expect(screen.queryByTestId('gate-child')).toBeNull();
  }, 60000);

  it('answers neither the campaign nor the refusal of a route the reader has left', async () => {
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

    await new Promise((resolve) => setTimeout(resolve, 200));
    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.queryByText(REFUSAL)).toBeNull();
  }, 60000);

  it('speaks from a warm cache on a fresh mount, and keeps that answer when its first read fails', async () => {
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
      await new Promise((resolve) => setTimeout(resolve, 700));
    });

    expect(screen.getByTestId('gate-child')).toHaveTextContent('Report on');
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
  }, 60000);

  it('keeps the answer another component left when StrictMode mounts it twice', async () => {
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
      await new Promise((resolve) => setTimeout(resolve, 700));
    });

    expect(screen.getByTestId('gate-child'), 'the remount cost the gate its answer').toHaveTextContent('Report on');
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
    expect(JSON.stringify(client.cache.extract()), 'the remount evicted the campaign').toContain(CAMPAIGN_ID);
  }, 60000);

  it('speaks a cached refusal on a fresh mount instead of waiting for the wire', async () => {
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
      await client.reFetchObservableQueries(true);
    });

    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.getByText(REFUSAL)).toBeInTheDocument();
  }, 60000);

  it('keeps refusing a withdrawn campaign while the next read runs from cache', async () => {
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
      void client.reFetchObservableQueries(true);
    });
    await new Promise((resolve) => setTimeout(resolve, 200));

    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.getByText(REFUSAL)).toBeInTheDocument();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 700));
    });
    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(screen.getByText(REFUSAL)).toBeInTheDocument();
  }, 60000);

  it('renders an answer that names a campaign beside an error, rather than an older refusal', async () => {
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

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
  }, 60000);

  it('keeps refusing a campaign that answered it is not there, while a later read is open', async () => {
    const client = new ApolloClient({
      link: new MockLink([
        read(campaignData()),
        read({ unitCampaign: null }),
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

    expect(screen.queryByTestId('gate-child')).toBeNull();
    expect(await screen.findByText(REFUSAL)).toBeInTheDocument();
    await act(async () => {
      await client.reFetchObservableQueries(true);
    });
    await waitFor(() => expect(screen.getByText(REFUSAL)).toBeInTheDocument());
    expect(screen.queryByTestId('gate-child')).toBeNull();
  }, 60000);

  it('treats a route that names no Unit as naming nothing, not as a different Unit', async () => {
    renderGate([read(campaignData({ unitId: 'UNIT-OTHER' }))], '');

    expect(await screen.findByTestId('gate-child')).toHaveTextContent('Report on');
  });

  it('keeps refusing a mismatched URL when a background revalidation fails', async () => {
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
    expect(alert.textContent).not.toContain('Failed to fetch');

    await userEvent.click(screen.getByTestId('report-gate-retry'));

    expect(await screen.findByTestId('gate-child')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('report-gate-failure')).toBeNull());
  });

  it('refuses a URL that pairs a Unit with a campaign that is not part of it', async () => {
    renderGate(
      [read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: 'UNIT-9999' }) })],
      UNIT_ID,
    );

    expect(await screen.findByText(/not part of that Unit/)).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('keeps the report on screen while the campaign is being revalidated', async () => {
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
    expect(screen.queryByTestId('report-gate-failure')).toBeNull();
  });
});
