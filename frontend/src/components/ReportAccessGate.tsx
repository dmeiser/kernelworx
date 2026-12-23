import React, { type ReactNode } from 'react';
import {
  UnitCampaignAccessGate,
  useUnitCampaignAccess,
  type UnitCampaignAccessGateCopy,
  type UnitCampaignAccessResult,
} from './UnitCampaignAccessGate';
import type { GqlUnitCampaignAdmin } from '../types/graphql-generated';

/* eslint-disable react-refresh/only-export-components -- Copy and hook shared by report pages collapsing mount waterfalls */
export const REPORT_GATE_COPY: UnitCampaignAccessGateCopy = {
  scopeMismatch: 'This campaign is not part of that Unit, so there is nothing to report on for that pair.',
  transportFailure: 'This campaign could not be loaded, so there is nothing to report on yet.',
  failureTestId: 'report-gate-failure',
  retryTestId: 'report-gate-retry',
};

export function useReportAccess(unitCampaignId: string, unitId?: string): UnitCampaignAccessResult {
  return useUnitCampaignAccess(unitCampaignId, unitId, REPORT_GATE_COPY);
}
/* eslint-enable react-refresh/only-export-components */

export const ReportAccessGate: React.FC<{
  unitCampaignId: string;
  unitId?: string;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = (props) => <UnitCampaignAccessGate {...props} copy={REPORT_GATE_COPY} />;
