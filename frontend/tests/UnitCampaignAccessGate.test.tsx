import { describe, expect, it } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { UnitCampaignAccessGate } from '../src/components/UnitCampaignAccessGate';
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
});
