import { useMemo, useState, useEffect, useCallback } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { useSnackbar } from '../hooks/useSnackbar';
import { LIST_MY_SHARED_CAMPAIGNS } from '../lib/graphql';
import { downloadBlob, xlsxBlob } from '../lib/reportExport';
import { sharedCampaignProductNames } from '../lib/sharedCampaignUnitSummary';
import { writeSharedCampaignWorkbook } from '../lib/sharedCampaignReportTables';
import { ReportBudgetError } from '../lib/reportModel';
import { loadSharedCampaignUnitReport, sharedCampaignScopeOfCampaign } from '../lib/sharedCampaignUnitReport';
import type { SharedCampaignUnitReport } from '../lib/sharedCampaignUnitReport';
import type { GqlSharedCampaign } from '../types';

import { getActiveCampaigns } from './campaignReportModel';
import type { ReportView } from './campaignReportModel';

export const useCampaignReportState = () => {
  const [reportView, setReportView] = useState<ReportView>('unit');

  const {
    campaigns,
    sharedCampaignsLoading,
    selectedSharedCampaignCode,
    setSelectedSharedCampaignCode,
    selectedCampaign,
    canGenerateReport,
  } = useSharedCampaignSelection();

  const { loaded, loading, error, refetch } = useUnitReport(selectedCampaign, canGenerateReport);

  const { message, open, key, show, close } = useSnackbar();

  const { handleGenerateReport, handleExportSellerReport, handleExportOrderDetails } = useReportActions({
    canGenerateReport,
    refetch,
    loaded,
    showSnackbar: show,
  });

  return {
    campaigns,
    sharedCampaignsLoading,
    selectedSharedCampaignCode,
    setSelectedSharedCampaignCode,
    selectedCampaign,
    canGenerateReport,
    loaded,
    loading,
    error,
    reportView,
    setReportView,
    handleGenerateReport,
    handleExportSellerReport,
    handleExportOrderDetails,
    snackbarMessage: message,
    snackbarOpen: open,
    snackbarKey: key,
    closeSnackbar: close,
  };
};

const useSharedCampaignSelection = () => {
  const [selectedSharedCampaignCode, setSelectedSharedCampaignCode] = useState<string>('');

  const { data: sharedCampaignsData, loading: sharedCampaignsLoading } = useQuery<{
    listMySharedCampaigns: GqlSharedCampaign[];
  }>(LIST_MY_SHARED_CAMPAIGNS);

  const campaigns = useMemo(() => getActiveCampaigns(sharedCampaignsData), [sharedCampaignsData]);

  useEffect(() => {
    if (campaigns.length === 1 && !selectedSharedCampaignCode) {
      setSelectedSharedCampaignCode(campaigns[0].sharedCampaignCode);
    }
  }, [campaigns, selectedSharedCampaignCode]);

  const selectedCampaign = useMemo(
    () => campaigns.find((campaign) => campaign.sharedCampaignCode === selectedSharedCampaignCode),
    [campaigns, selectedSharedCampaignCode],
  );

  return {
    campaigns,
    sharedCampaignsLoading,
    selectedSharedCampaignCode,
    setSelectedSharedCampaignCode,
    selectedCampaign,
    canGenerateReport: Boolean(selectedCampaign),
  };
};

type LoadedReportState = { scopeKey: string; report?: SharedCampaignUnitReport };

type SharedCampaignUnitReportScope = Parameters<typeof loadSharedCampaignUnitReport>[1];

const scopeFromKey = (scopeKey: string): SharedCampaignUnitReportScope | undefined =>
  scopeKey ? (JSON.parse(scopeKey) as SharedCampaignUnitReportScope) : undefined;

const runUnitReportLoad = async (
  client: ReturnType<typeof useApolloClient>,
  scope: SharedCampaignUnitReportScope,
  scopeKey: string,
  controller: AbortController,
  setLoadedState: (state: LoadedReportState) => void,
  setLoading: (loading: boolean) => void,
  setError: (error: Error | null) => void,
): Promise<void> => {
  try {
    const next = await loadSharedCampaignUnitReport(client, scope, { signal: controller.signal });
    if (!controller.signal.aborted) setLoadedState({ scopeKey, report: next });
  } catch (cause) {
    failUnitReportLoad(cause, controller.signal, scopeKey, setLoadedState, setError);
  } finally {
    if (!controller.signal.aborted) setLoading(false);
  }
};

const failUnitReportLoad = (
  cause: unknown,
  signal: AbortSignal,
  scopeKey: string,
  setLoadedState: (state: LoadedReportState) => void,
  setError: (error: Error | null) => void,
): void => {
  if (signal.aborted) return;
  setLoadedState({ scopeKey });
  setError(cause instanceof Error ? cause : new Error('Failed to load the report.'));
};

const useUnitReport = (selectedCampaign: GqlSharedCampaign | undefined, canGenerateReport: boolean) => {
  const client = useApolloClient();
  const scopeKey = selectedCampaign ? JSON.stringify(sharedCampaignScopeOfCampaign(selectedCampaign)) : '';
  const scope = useMemo(() => scopeFromKey(scopeKey), [scopeKey]);
  // Tag results by scopeKey so campaign switches hide stale reports while same-scope refetches keep current rows.
  const [loadedState, setLoadedState] = useState<LoadedReportState>({ scopeKey: '' });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [reloadCount, setReloadCount] = useState(0);

  useEffect(() => {
    if (!canGenerateReport || !scope) {
      setLoadedState({ scopeKey: '' });
      setLoading(false);
      setError(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void runUnitReportLoad(client, scope, scopeKey, controller, setLoadedState, setLoading, setError);
    return () => controller.abort();
  }, [client, scope, scopeKey, canGenerateReport, reloadCount]);

  const loaded = loadedState.scopeKey === scopeKey ? loadedState.report : undefined;
  const refetch = useCallback(() => {
    setReloadCount((count) => count + 1);
  }, []);

  return { loaded, loading, error, refetch };
};

const createGenerateHandler = (canGenerate: boolean, refetch: () => void) => {
  if (!canGenerate) return;
  refetch();
};

const downloadSharedCampaignTable = async (table: Parameters<typeof writeSharedCampaignWorkbook>[0]) => {
  const bytes = await writeSharedCampaignWorkbook(table);
  downloadBlob(xlsxBlob(bytes), table.fileName);
};

const reportDownloadFailure = (err: unknown, label: string, showSnackbar: (message: string) => void): void => {
  if (err instanceof ReportBudgetError) {
    showSnackbar(err.message);
    return;
  }
  if (import.meta.env.DEV) {
    console.error(`Failed to download ${label}:`, err);
  }
  showSnackbar('Failed to download Excel file. Please try again.');
};

const createExportSellerHandler = async (
  loaded: SharedCampaignUnitReport | undefined,
  showSnackbar: (message: string) => void,
) => {
  if (!loaded || !sharedCampaignProductNames(loaded.summary).length) return;
  try {
    await downloadSharedCampaignTable(loaded.sellerTable);
  } catch (err) {
    reportDownloadFailure(err, 'seller report', showSnackbar);
  }
};

const createExportOrderHandler = async (loaded: SharedCampaignUnitReport, showSnackbar: (message: string) => void) => {
  try {
    await downloadSharedCampaignTable(loaded.orderTable);
  } catch (err) {
    reportDownloadFailure(err, 'order details', showSnackbar);
  }
};

const useReportActions = ({
  canGenerateReport,
  refetch,
  loaded,
  showSnackbar,
}: {
  canGenerateReport: boolean;
  refetch: () => void;
  loaded: SharedCampaignUnitReport | undefined;
  showSnackbar: (message: string) => void;
}) => {
  const handleGenerateReport = useCallback(
    () => createGenerateHandler(canGenerateReport, refetch),
    [canGenerateReport, refetch],
  );

  const handleExportSellerReport = useCallback(() => {
    void createExportSellerHandler(loaded, showSnackbar);
  }, [loaded, showSnackbar]);

  const handleExportOrderDetails = useCallback(() => {
    if (!loaded || !sharedCampaignProductNames(loaded.summary).length || !loaded.orderTable.rows.length) return;
    void createExportOrderHandler(loaded, showSnackbar);
  }, [loaded, showSnackbar]);

  return {
    handleGenerateReport,
    handleExportSellerReport,
    handleExportOrderDetails,
  };
};
