/**
 * The scope a report URL names.
 *
 * Every report screen is addressed by the campaign it reports on, and the report is
 * a link another admin of the same campaign can be handed. Reading that scope in one
 * place is what keeps the screens addressing the same thing, with empty strings where
 * a URL does not name one rather than an `undefined` that a read would quietly drop.
 */

import { useParams } from 'react-router-dom';

export interface ReportParams {
  unitId: string;
  unitCampaignId: string;
}

/** The scope named by a set of route parameters. */
export function reportParamsOf(params: Readonly<Record<string, string | undefined>>): ReportParams {
  return { unitId: params.unitId ?? '', unitCampaignId: params.unitCampaignId ?? '' };
}

export function useReportParams(): ReportParams {
  return reportParamsOf(useParams());
}
