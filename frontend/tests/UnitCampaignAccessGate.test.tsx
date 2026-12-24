import { describe, expect, it } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApolloClient, InMemoryCache } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { MockLink } from '@apollo/client/testing';
import { MockedProvider } from '@apollo/client/testing/react';
import { UnitCampaignAccessGate, UnitCampaignGateView, useUnitCampaignAccess } from '../src/components/UnitCampaignAccessGate';
import { GET_UNIT_CAMPAIGN } from '../src/lib/graphql';
import { campaignFixture } from './helpers/unitFixtures';

const UNIT_ID = 'UNIT-3149';
const CAMPAIGN_ID = 'UNITCAMP-fall';

function read(data: unknown) {
  return { request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } }, result: { data } };
}

const transportFailure = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  error: new TypeError('Failed to fetch'),
};

function renderGate(mocks: unknown[], unitId: string = UNIT_ID) {
  return render(
    <MockedProvider mocks={mocks as never}>
      <UnitCampaignAccessGate unitCampaignId={CAMPAIGN_ID} unitId={unitId}>
        {(campaign) => <div data-testid="gate-child">{campaign.campaignName}</div>}
      </UnitCampaignAccessGate>
    </MockedProvider>,
  );
}

describe('UnitCampaignAccessGate', () => {
  it('renders children for a campaign matching the requested Unit', async () => {
    renderGate([read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) })]);

    expect(await screen.findByTestId('gate-child')).toBeInTheDocument();
  });

  it('uses neutral copy for a Unit/campaign mismatch without report wording', async () => {
    renderGate([read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: 'UNIT-9999' }) })]);

    expect(await screen.findByText('This campaign is not part of that Unit.')).toBeInTheDocument();
    expect(screen.queryByText(/nothing to report on/i)).toBeNull();
    expect(screen.queryByTestId('gate-child')).toBeNull();
  });

  it('uses neutral copy for a transport failure and retries on click', async () => {
    renderGate([
      transportFailure,
      read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
    ]);

    const failure = await screen.findByTestId('unit-campaign-gate-failure');
    expect(failure.textContent).toContain('This campaign could not be loaded.');
    expect(failure.textContent).not.toMatch(/nothing to report on/i);
    expect(failure.textContent).not.toContain('Failed to fetch');

    await userEvent.click(screen.getByTestId('unit-campaign-gate-retry'));

    expect(await screen.findByTestId('gate-child')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('unit-campaign-gate-failure')).toBeNull());
  });

  it('scopes held state and cache eviction per unitCampaignId when useUnitCampaignAccess changes routes', async () => {
    const otherId = 'UNITCAMP-winter';
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: new MockLink([
        read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
        {
          request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: otherId } },
          error: new TypeError('Failed to fetch'),
        },
      ] as never),
    });
    function Probe({ unitCampaignId }: { unitCampaignId: string }) {
      const { gate, copy, retry } = useUnitCampaignAccess(unitCampaignId, UNIT_ID);
      return (
        <UnitCampaignGateView gate={gate} copy={copy} onRetry={retry}>
          {(campaign) => <div data-testid="gate-child">{campaign.campaignName}</div>}
        </UnitCampaignGateView>
      );
    }

    const view = render(
      <ApolloProvider client={client}>
        <Probe unitCampaignId={CAMPAIGN_ID} />
      </ApolloProvider>,
    );
    expect(await screen.findByTestId('gate-child')).toBeInTheDocument();

    view.rerender(
      <ApolloProvider client={client}>
        <Probe unitCampaignId={otherId} />
      </ApolloProvider>,
    );
    expect(await screen.findByTestId('unit-campaign-gate-failure')).toBeInTheDocument();
    expect(screen.queryByTestId('gate-child')).toBeNull();

    await new Promise((resolve) => setTimeout(resolve, 25));
    expect(JSON.stringify(client.cache.extract())).not.toContain(CAMPAIGN_ID);
  });

  it('keeps unitCampaign cached across concurrent consumers and cross-instance handoffs until all unmount', async () => {
    const client = new ApolloClient({
      cache: new InMemoryCache(),
      link: new MockLink([read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) })] as never),
    });
    function HookConsumer({ label }: { label: string }) {
      const { gate, copy, retry } = useUnitCampaignAccess(CAMPAIGN_ID, UNIT_ID);
      return (
        <UnitCampaignGateView gate={gate} copy={copy} onRetry={retry}>
          {(campaign) => <div data-testid={`hook-${label}`}>{campaign.campaignName}</div>}
        </UnitCampaignGateView>
      );
    }

    const view = render(
      <ApolloProvider client={client}>
        <UnitCampaignAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-a">{campaign.campaignName}</div>}
        </UnitCampaignAccessGate>
        <HookConsumer label="b" />
      </ApolloProvider>,
    );
    expect(await screen.findByTestId('gate-a')).toBeInTheDocument();
    expect(await screen.findByTestId('hook-b')).toBeInTheDocument();

    // Unmounting one concurrent consumer must not evict data used by the other.
    view.rerender(
      <ApolloProvider client={client}>
        <HookConsumer label="b" />
      </ApolloProvider>,
    );
    await new Promise((resolve) => setTimeout(resolve, 25));
    expect(JSON.stringify(client.cache.extract())).toContain(CAMPAIGN_ID);

    // Cross-instance handoff (HookConsumer -> UnitCampaignAccessGate) keeps cache warm.
    view.rerender(
      <ApolloProvider client={client}>
        <UnitCampaignAccessGate unitCampaignId={CAMPAIGN_ID} unitId={UNIT_ID}>
          {(campaign) => <div data-testid="gate-c">{campaign.campaignName}</div>}
        </UnitCampaignAccessGate>
      </ApolloProvider>,
    );
    expect(screen.getByTestId('gate-c')).toBeInTheDocument();
    await new Promise((resolve) => setTimeout(resolve, 25));
    expect(JSON.stringify(client.cache.extract())).toContain(CAMPAIGN_ID);

    // Unmounting the final consumer evicts the cached campaign.
    view.unmount();
    await new Promise((resolve) => setTimeout(resolve, 25));
    expect(JSON.stringify(client.cache.extract())).not.toContain(CAMPAIGN_ID);
  });

  it('returns the supplied copy object from useUnitCampaignAccess for UnitCampaignGateView', async () => {
    const customCopy = {
      scopeMismatch: 'Custom mismatch copy.',
      transportFailure: 'Custom failure copy.',
      failureTestId: 'custom-gate-failure',
      retryTestId: 'custom-gate-retry',
    };
    function CustomProbe() {
      const access = useUnitCampaignAccess(CAMPAIGN_ID, UNIT_ID, customCopy);
      return (
        <UnitCampaignGateView gate={access.gate} copy={access.copy} onRetry={access.retry}>
          {(campaign) => <div data-testid="gate-child">{campaign.campaignName}</div>}
        </UnitCampaignGateView>
      );
    }

    render(
      <MockedProvider mocks={[transportFailure] as never}>
        <CustomProbe />
      </MockedProvider>,
    );
    const failure = await screen.findByTestId('custom-gate-failure');
    expect(failure).toHaveTextContent('Custom failure copy.');
    expect(screen.getByTestId('custom-gate-retry')).toBeInTheDocument();
  });
});
