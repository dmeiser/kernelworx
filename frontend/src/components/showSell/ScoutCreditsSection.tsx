/**
 * ScoutCreditsSection - the approved Show & Sell scout credits on one unit
 * campaign's seller campaigns.
 *
 * Queries UNIT_CAMPAIGN_CREDIT_SUMMARIES (network-only) and renders one card
 * per scout: the seller name (or the profile id when the seller name is
 * absent), the approved credit amount via formatCents, the count of finalized
 * credit events, and an inline per-event breakdown (event id, minutes worked,
 * and the event's credit amount). Beneath the list, the total approved Show &
 * Sell credit across all scouts is shown.
 */

import React from 'react';
import { useQuery } from '@apollo/client/react';
import { Chip, Stack, Typography } from '@mui/material';

import { UNIT_CAMPAIGN_CREDIT_SUMMARIES } from '../../lib/showAndSellGraphql';
import { formatCents } from '../../lib/money';
import { LoadingState } from '../LoadingState';
import { ErrorAlert } from '../ErrorAlert';
import type {
  GqlUnitCampaignCreditSummariesQuery,
  GqlScoutCampaignCreditSummaryFieldsFragment,
} from '../../types';

/** One scout's credit summary, as fetched by UNIT_CAMPAIGN_CREDIT_SUMMARIES. */
type CreditSummaryRow = GqlScoutCampaignCreditSummaryFieldsFragment;
type CreditEntryRow = CreditSummaryRow['entries'][number];

/** The credit summaries from the query result (empty while there is no data). */
const queriedSummaries = (data: GqlUnitCampaignCreditSummariesQuery | undefined): CreditSummaryRow[] =>
  data?.unitCampaignCreditSummaries ?? [];

/** The scout's display name: the seller name, or the profile id when absent. */
const scoutDisplayName = (summary: CreditSummaryRow): string => summary.sellerName || summary.profileId;

/** The credit-event-count chip label, pluralized. */
const creditEventCountLabel = (count: number): string => `${count} ${count === 1 ? 'credit event' : 'credit events'}`;

/** One credit entry line: event id, minutes worked, and the credit amount. */
const creditEntryLine = (entry: CreditEntryRow): string =>
  `${entry.showAndSellId} · ${entry.actualMinutes} min · ${formatCents(entry.amountCents)}`;

/** The total approved credit cents across every scout summary. */
const totalApprovedCents = (summaries: CreditSummaryRow[]): number =>
  summaries.reduce((total, summary) => total + summary.approvedAmountCents, 0);

interface ScoutCreditCardProps {
  summary: CreditSummaryRow;
}

/** One scout's credit card: name, approved amount, event count, and the per-event breakdown. */
const ScoutCreditCard: React.FC<ScoutCreditCardProps> = ({ summary }) => (
  <Stack spacing={1} sx={{ py: 1, borderBottom: 1, borderColor: 'divider' }}>
    <Stack direction="row" spacing={1} sx={{ flexWrap: 'wrap', alignItems: 'center' }}>
      <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
        {scoutDisplayName(summary)}
      </Typography>
      <Chip label={formatCents(summary.approvedAmountCents)} size="small" />
      <Chip label={creditEventCountLabel(summary.entries.length)} size="small" variant="outlined" />
    </Stack>
    <Stack spacing={0.5}>
      <Typography variant="body2" color="text.secondary">
        Credit by Show &amp; Sell event
      </Typography>
      {summary.entries.map((entry) => (
        <Typography key={`${entry.showAndSellId}-${entry.finalizationId}`} variant="body2">
          {creditEntryLine(entry)}
        </Typography>
      ))}
    </Stack>
  </Stack>
);

interface CreditSummariesContentProps {
  loading: boolean;
  error?: Error;
  summaries: CreditSummaryRow[];
}

/** Loading / error / empty / scout credit cards for the list. */
const CreditSummariesContent: React.FC<CreditSummariesContentProps> = ({ loading, error, summaries }) => {
  if (loading) {
    return <LoadingState minHeight="200px" />;
  }
  if (error !== undefined) {
    return <ErrorAlert message={`Failed to load Scout Credits: ${error.message}`} />;
  }
  if (summaries.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No approved Show &amp; Sell credits yet.
      </Typography>
    );
  }
  return (
    <Stack spacing={0}>
      {summaries.map((summary) => (
        <ScoutCreditCard key={`${summary.profileId}#${summary.campaignId}`} summary={summary} />
      ))}
    </Stack>
  );
};

export interface ScoutCreditsSectionProps {
  unitCampaignId: string;
}

/** The scout credits section: the summaries list and the total approved credit. */
export const ScoutCreditsSection: React.FC<ScoutCreditsSectionProps> = ({ unitCampaignId }) => {
  const { data, loading, error } = useQuery<GqlUnitCampaignCreditSummariesQuery>(
    UNIT_CAMPAIGN_CREDIT_SUMMARIES,
    {
      variables: { unitCampaignId },
      fetchPolicy: 'network-only',
    },
  );

  const summaries = queriedSummaries(data);

  return (
    <Stack spacing={2}>
      <Typography variant="h6">Scout Credits</Typography>
      <CreditSummariesContent loading={loading} error={error} summaries={summaries} />
      {summaries.length > 0 && (
        <Typography variant="body2">
          Total approved Show &amp; Sell credit: {formatCents(totalApprovedCents(summaries))}
        </Typography>
      )}
    </Stack>
  );
};
