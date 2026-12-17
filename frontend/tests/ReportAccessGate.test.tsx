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
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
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
  const error = new Error(message) as Error & { graphQLErrors: Array<{ message: string; extensions: { code: string } }> };
  error.graphQLErrors = [{ message, extensions: { code } }];
  return error;
}

/** A transport failure, in the shape Apollo v4 hands a screen: the fetch's own TypeError. */
const transportFailure = {
  request: { query: GET_UNIT_CAMPAIGN, variables: { unitCampaignId: CAMPAIGN_ID } },
  error: new TypeError('Failed to fetch'),
};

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
    renderGate([read({ unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: 'UNIT-9999' }) })], UNIT_ID);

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
