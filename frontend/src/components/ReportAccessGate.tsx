/**
 * The two things every report screen needs before it can report (checklist §7.4.1).
 *
 * A report's scope is in its URL — the campaign it reports on — and the first thing
 * the screen does is ask the API whether that campaign is the caller's. The answer
 * arrives in three shapes, and all three belong to the same sentence: the campaign,
 * or the reason there is nothing to report on. Getting that sentence once is what
 * keeps five report screens from writing five slightly different refusals.
 *
 * There is no redirect here. A grant-less account reaches the screen and is refused
 * by the resolver, so what it sees is the API's refusal, not a detour that hides the
 * feature from accounts the resolver would have let through.
 */

import React, { type ReactNode } from 'react';
import { useQuery } from '@apollo/client/react';
import { GET_UNIT_CAMPAIGN } from '../lib/graphql';
import { ErrorAlert } from './ErrorAlert';
import { LoadingState } from './LoadingState';
import type { GqlGetUnitCampaignQuery, GqlUnitCampaignAdmin } from '../types/graphql-generated';

export const ReportAccessGate: React.FC<{
  unitCampaignId: string;
  /** Rendered only once the API answered with a campaign this caller may read. */
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = ({ unitCampaignId, children }) => {
  const query = useQuery<GqlGetUnitCampaignQuery>(GET_UNIT_CAMPAIGN, { variables: { unitCampaignId } });
  if (query.error !== undefined) return <ErrorAlert message={query.error.message} />;
  if (query.loading) return <LoadingState />;
  const campaign = query.data?.unitCampaign;
  if (campaign == null) return <ErrorAlert message="This campaign is not yours, or it no longer exists." />;
  return <>{children(campaign)}</>;
};
