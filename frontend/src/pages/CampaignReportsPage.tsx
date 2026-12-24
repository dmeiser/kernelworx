import React from 'react';
import { Box, Stack, Alert, Snackbar } from '@mui/material';
import { Assessment as ReportIcon } from '@mui/icons-material';
import { PageHeader } from '../components/PageHeader';

import { useCampaignReportState } from './useCampaignReportState';
import { CampaignSelectorCard } from './CampaignReportSelector';
import { ReportPanels } from './CampaignReportSections';

export const CampaignReportsPage: React.FC = () => {
  const {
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
    snackbarMessage,
    snackbarOpen,
    snackbarKey,
    closeSnackbar,
  } = useCampaignReportState();

  return (
    <Box sx={{ p: 3 }}>
      <Stack spacing={3}>
        <PageHeader
          title="Shared Campaign Reports"
          subtitle="View aggregated sales data for all sellers in your shared campaigns"
          icon={ReportIcon}
        />

        <CampaignSelectorCard
          campaigns={campaigns}
          selectedCode={selectedSharedCampaignCode}
          loading={sharedCampaignsLoading}
          selectedCampaign={selectedCampaign}
          onSelect={setSelectedSharedCampaignCode}
          onGenerate={handleGenerateReport}
          canGenerate={canGenerateReport}
          loadingReport={loading}
        />

        {error ? <Alert severity="error">Error loading report: {error.message}</Alert> : null}

        <ReportPanels
          report={loaded}
          reportView={reportView}
          onChangeView={setReportView}
          onExportSellerReport={handleExportSellerReport}
          onExportOrderDetails={handleExportOrderDetails}
        />
      </Stack>

      <Snackbar
        key={snackbarKey}
        open={snackbarOpen}
        autoHideDuration={4000}
        onClose={closeSnackbar}
        message={snackbarMessage}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}
      />
    </Box>
  );
};
