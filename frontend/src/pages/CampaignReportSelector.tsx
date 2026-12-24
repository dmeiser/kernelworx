import React from 'react';
import { Typography, Paper, Stack, Button, CircularProgress, TextField, MenuItem, Alert } from '@mui/material';
import { Assessment as ReportIcon } from '@mui/icons-material';
import type { GqlSharedCampaign } from '../types';

interface CampaignSelectorProps {
  campaigns: GqlSharedCampaign[];
  selectedCode: string;
  loading: boolean;
  selectedCampaign: GqlSharedCampaign | undefined;
  onSelect: (code: string) => void;
  onGenerate: () => void;
  canGenerate: boolean;
  loadingReport: boolean;
}

export const CampaignSelectorCard: React.FC<CampaignSelectorProps> = ({
  campaigns,
  selectedCode,
  loading,
  selectedCampaign,
  onSelect,
  onGenerate,
  canGenerate,
  loadingReport,
}) => {
  if (loading) {
    return (
      <CampaignSelectorShell>
        <CircularProgress />
      </CampaignSelectorShell>
    );
  }

  if (!campaigns.length) {
    return (
      <CampaignSelectorShell>
        <Alert severity="info">
          You don't have any active shared campaigns yet. Create one to start generating reports.
        </Alert>
      </CampaignSelectorShell>
    );
  }

  return (
    <CampaignSelectorShell>
      <CampaignSelectorForm
        campaigns={campaigns}
        selectedCode={selectedCode}
        selectedCampaign={selectedCampaign}
        onSelect={onSelect}
        onGenerate={onGenerate}
        canGenerate={canGenerate}
        loadingReport={loadingReport}
      />
    </CampaignSelectorShell>
  );
};

const CampaignSelectorShell: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <Paper sx={{ p: 3 }}>
    <Stack spacing={2}>
      <Typography variant="h6">Select Shared Campaign</Typography>
      {children}
    </Stack>
  </Paper>
);

const CampaignSelectorForm: React.FC<{
  campaigns: GqlSharedCampaign[];
  selectedCode: string;
  selectedCampaign: GqlSharedCampaign | undefined;
  onSelect: (code: string) => void;
  onGenerate: () => void;
  canGenerate: boolean;
  loadingReport: boolean;
}> = ({ campaigns, selectedCode, selectedCampaign, onSelect, onGenerate, canGenerate, loadingReport }) => (
  <Stack spacing={2}>
    <TextField
      select
      label="Shared Campaign"
      value={selectedCode}
      onChange={(event) => onSelect(event.target.value)}
      fullWidth
      helperText="Select a shared campaign to view its sales report"
    >
      {campaigns.map((campaign) => (
        <MenuItem key={campaign.sharedCampaignCode} value={campaign.sharedCampaignCode}>
          {campaign.unitType} {campaign.unitNumber} - {campaign.campaignName} {campaign.campaignYear} (
          {campaign.catalog?.catalogName ?? 'Unknown'}){campaign.description ? ` - ${campaign.description}` : ''}
        </MenuItem>
      ))}
    </TextField>

    {selectedCampaign ? <CampaignDetails campaign={selectedCampaign} /> : null}

    <Button
      variant="contained"
      onClick={onGenerate}
      disabled={!canGenerate || loadingReport}
      startIcon={loadingReport ? <CircularProgress size={20} /> : <ReportIcon />}
    >
      {loadingReport ? 'Generating...' : 'Generate Report'}
    </Button>
  </Stack>
);

const CampaignDetails: React.FC<{ campaign: GqlSharedCampaign }> = ({ campaign }) => (
  <Paper variant="outlined" sx={{ p: 2, bgcolor: 'grey.50' }}>
    <Typography variant="subtitle2" gutterBottom>
      Campaign Details:
    </Typography>
    <Stack spacing={0.5}>
      <Typography variant="body2">
        <strong>Unit:</strong> {campaign.unitType} {campaign.unitNumber}
      </Typography>
      <Typography variant="body2">
        <strong>Location:</strong> {campaign.city}, {campaign.state}
      </Typography>
      <Typography variant="body2">
        <strong>Campaign:</strong> {campaign.campaignName} {campaign.campaignYear}
      </Typography>
      <Typography variant="body2">
        <strong>Catalog:</strong> {campaign.catalog?.catalogName ?? 'Unknown'}
      </Typography>
    </Stack>
  </Paper>
);
