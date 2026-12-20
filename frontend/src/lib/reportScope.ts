import { useParams } from 'react-router-dom';

export interface ReportParams {
  unitId: string;
  unitCampaignId: string;
}

export function reportParamsOf(params: Readonly<Record<string, string | undefined>>): ReportParams {
  return { unitId: params.unitId ?? '', unitCampaignId: params.unitCampaignId ?? '' };
}

export function useReportParams(): ReportParams {
  return reportParamsOf(useParams());
}
