/**
 * Tests for ScoutCreditsSection.
 *
 * Covers the loading / query-error / empty states, the populated list (the
 * seller name, the profile-id fallback when the seller name is absent, the
 * approved amount, the pluralized credit-event count, the per-event
 * breakdown lines, and the total approved credit across all scouts).
 */

import { describe, test, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { ScoutCreditsSection } from '../../../src/components/showSell/ScoutCreditsSection';
import { UNIT_CAMPAIGN_CREDIT_SUMMARIES } from '../../../src/lib/showAndSellGraphql';
import type { GqlScoutCampaignCreditSummaryFieldsFragment } from '../../../src/types';

type SummaryRow = GqlScoutCampaignCreditSummaryFieldsFragment;
type EntryRow = SummaryRow['entries'][number];

/** One credit entry; overrides replace individual fields. */
const makeEntry = (overrides: Partial<EntryRow> = {}): EntryRow => ({
  __typename: 'ScoutCreditEventEntry',
  showAndSellId: 'ss-1',
  finalizationId: 'fin-1',
  amountCents: 1200,
  actualMinutes: 45,
  ...overrides,
});

/** One credit summary; overrides replace individual fields. */
const makeSummary = (overrides: Partial<SummaryRow> = {}): SummaryRow => ({
  __typename: 'ScoutCampaignCreditSummary',
  unitCampaignId: 'uc-1',
  campaignId: 'campaign-1',
  profileId: 'profile-1',
  sellerName: 'Alice Seller',
  approvedAmountCents: 3000,
  version: 1,
  updatedAt: null,
  entries: [makeEntry()],
  ...overrides,
});

/** Two scouts: one named with two events, one unnamed (profile-id fallback) with one event. */
const SUMMARIES: SummaryRow[] = [
  makeSummary({
    entries: [
      makeEntry(),
      makeEntry({
        showAndSellId: 'ss-2',
        finalizationId: 'fin-2',
        amountCents: 1800,
        actualMinutes: 30,
      }),
    ],
  }),
  makeSummary({
    profileId: 'profile-2',
    sellerName: null,
    approvedAmountCents: 700,
    entries: [
      makeEntry({
        showAndSellId: 'ss-3',
        finalizationId: 'fin-3',
        amountCents: 500,
        actualMinutes: 60,
      }),
    ],
  }),
];

/** A summaries mock matching any request, yielding the given summaries. */
const summariesMock = (summaries: SummaryRow[]): MockedResponse => ({
  request: { query: UNIT_CAMPAIGN_CREDIT_SUMMARIES, variables: () => true },
  result: { data: { unitCampaignCreditSummaries: summaries } },
});

const summariesErrorMock: MockedResponse = {
  request: { query: UNIT_CAMPAIGN_CREDIT_SUMMARIES, variables: () => true },
  error: new Error('credits refused'),
};

function renderSection(mocks: MockedResponse[]) {
  return render(
    <MockedProvider mocks={mocks}>
      <ScoutCreditsSection unitCampaignId="uc-1" />
    </MockedProvider>,
  );
}

describe('ScoutCreditsSection', () => {
  test('shows the loading spinner while the summaries query is in flight', () => {
    renderSection([
      {
        request: { query: UNIT_CAMPAIGN_CREDIT_SUMMARIES, variables: () => true },
        result: { data: { unitCampaignCreditSummaries: [] } },
        delay: Infinity, // Never resolves
      },
    ]);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
  });

  test('surfaces a query error as an alert', async () => {
    renderSection([summariesErrorMock]);
    await screen.findByText(/Failed to load Scout Credits: credits refused/);
  });

  test('shows the empty state when there are no approved credits yet', async () => {
    renderSection([summariesMock([])]);
    await screen.findByText('No approved Show & Sell credits yet.');
    // The total line only renders with at least one summary.
    expect(screen.queryByText(/Total approved/)).not.toBeInTheDocument();
  });

  test('renders the scout cards with the per-event breakdown and the total', async () => {
    renderSection([summariesMock(SUMMARIES)]);
    await screen.findByText('Alice Seller');

    expect(screen.getByRole('heading', { name: 'Scout Credits' })).toBeInTheDocument();

    // The named scout: approved amount and the pluralized event count.
    expect(screen.getByText('$30.00')).toBeInTheDocument();
    expect(screen.getByText('2 credit events')).toBeInTheDocument();

    // The unnamed scout falls back to the profile id.
    expect(screen.getByText('profile-2')).toBeInTheDocument();
    expect(screen.getByText('$7.00')).toBeInTheDocument();
    expect(screen.getByText('1 credit event')).toBeInTheDocument();

    // The inline per-event breakdown lines.
    expect(screen.getByText('ss-1 · 45 min · $12.00')).toBeInTheDocument();
    expect(screen.getByText('ss-2 · 30 min · $18.00')).toBeInTheDocument();
    expect(screen.getByText('ss-3 · 60 min · $5.00')).toBeInTheDocument();

    // The total approved credit across all scouts.
    expect(screen.getByText('Total approved Show & Sell credit: $37.00')).toBeInTheDocument();
  });

  test('renders multiple rows sharing a profileId across distinct campaigns without key collision', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    try {
      renderSection([
        summariesMock([
          makeSummary({ profileId: 'profile-1', campaignId: 'campaign-1', sellerName: 'Alice Fall' }),
          makeSummary({ profileId: 'profile-1', campaignId: 'campaign-2', sellerName: 'Alice Spring' }),
        ]),
      ]);
      expect(await screen.findByText('Alice Fall')).toBeInTheDocument();
      expect(screen.getByText('Alice Spring')).toBeInTheDocument();
      expect(errorSpy).not.toHaveBeenCalled();
    } finally {
      errorSpy.mockRestore();
    }
  });
});
