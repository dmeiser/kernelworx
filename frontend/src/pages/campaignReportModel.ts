import React from 'react';
import { formatCurrency } from '../lib/api-utils';
import type { SharedCampaignReportCell } from '../lib/sharedCampaignReportTables';
import type { GqlSharedCampaign } from '../types';

export type ReportView = 'summary' | 'detailed' | 'unit';

type ColumnAlign = 'left' | 'center' | 'right';

export const getActiveCampaigns = (data?: { listMySharedCampaigns: GqlSharedCampaign[] }) =>
  data?.listMySharedCampaigns?.filter((campaign) => campaign.isActive) || [];

export const screenColumnAlign = (index: number, columnCount: number, leadingColumns: number): ColumnAlign => {
  if (index < leadingColumns) return 'left';
  return index === columnCount - 1 ? 'right' : 'center';
};

export const screenCellText = (cell: SharedCampaignReportCell, isMoney: boolean): React.ReactNode =>
  isMoney && typeof cell === 'number' ? formatCurrency(cell) : cell;
