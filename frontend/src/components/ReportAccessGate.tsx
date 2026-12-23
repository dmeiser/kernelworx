import React, { type ReactNode } from 'react';
import { UnitCampaignAccessGate, type UnitCampaignAccessGateCopy } from './UnitCampaignAccessGate';
import type { GqlUnitCampaignAdmin } from '../types/graphql-generated';

const REPORT_GATE_COPY: UnitCampaignAccessGateCopy = {
  scopeMismatch: 'This campaign is not part of that Unit, so there is nothing to report on for that pair.',
  transportFailure: 'This campaign could not be loaded, so there is nothing to report on yet.',
  failureTestId: 'report-gate-failure',
  retryTestId: 'report-gate-retry',
};

export const ReportAccessGate: React.FC<{
  unitCampaignId: string;
  unitId?: string;
  children: (campaign: GqlUnitCampaignAdmin) => ReactNode;
}> = (props) => <UnitCampaignAccessGate {...props} copy={REPORT_GATE_COPY} />;
