/**
 * CreateCampaignPage component - Page for creating a new sales campaign
 */

import React, { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Box,
  Typography,
  Button,
  Stack,
  Paper,
  Container,
  CircularProgress,
  Alert,
  Divider,
  TextField,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
} from '@mui/material';
import { Save as SaveIcon } from '@mui/icons-material';
import { useCreateCampaignPageSetup } from '../hooks/useCreateCampaignPageSetup';
import { CatalogSection } from '../components/CatalogSection';
import { CampaignYearField } from '../components/CampaignYearField';
import { PageHeader } from '../components/PageHeader';
import { UnitInfoSection } from '../components/UnitInfoSection';
import type { GqlSellerProfile } from '../types';

type Profile = Pick<GqlSellerProfile, 'profileId' | 'sellerName' | 'isOwner'>;

// ============================================================================
// Form Sections
// ============================================================================

interface ProfileSectionProps {
  profileId: string;
  onProfileChange: (id: string) => void;
  profiles: Profile[];
  profilesLoading: boolean;
  submitting: boolean;
}

const ProfileSection: React.FC<ProfileSectionProps> = ({
  profileId,
  onProfileChange,
  profiles,
  profilesLoading,
  submitting,
}) => (
  <Box>
    <Typography variant="h6" gutterBottom>
      Select Profile *
    </Typography>
    <FormControl fullWidth disabled={submitting}>
      <InputLabel id="profile-select-label">Select Profile</InputLabel>
      <Select
        labelId="profile-select-label"
        value={profileId}
        onChange={(e) => onProfileChange(e.target.value)}
        label="Select Profile"
      >
        {profilesLoading && (
          <MenuItem disabled>
            <CircularProgress size={20} sx={{ mr: 1 }} />
            Loading profiles...
          </MenuItem>
        )}
        {profiles.length === 0 && !profilesLoading && <MenuItem disabled>No profiles available</MenuItem>}
        {profiles.map((profile) => (
          <MenuItem key={profile.profileId} value={profile.profileId}>
            {profile.sellerName}
            {profile.isOwner ? ' (Owner)' : ' (Shared)'}
          </MenuItem>
        ))}
      </Select>
    </FormControl>
  </Box>
);

interface CampaignNameYearSectionProps {
  campaignName: string;
  onCampaignNameChange: (value: string) => void;
  campaignYear: number;
  onCampaignYearChange: (value: number) => void;
  submitting: boolean;
}

const CampaignNameYearSection: React.FC<CampaignNameYearSectionProps> = ({
  campaignName,
  onCampaignNameChange,
  campaignYear,
  onCampaignYearChange,
  submitting,
}) => (
  <Box>
    <Typography variant="h6" gutterBottom>
      Campaign Information
    </Typography>
    <Stack spacing={2}>
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
        <TextField
          label="Campaign Name"
          value={campaignName}
          onChange={(e) => onCampaignNameChange(e.target.value)}
          placeholder="e.g., Fall 2026, Spring Fundraiser"
          required
          fullWidth
          disabled={submitting}
        />
        <CampaignYearField
          label="Year"
          value={campaignYear}
          onChange={onCampaignYearChange}
          disabled={submitting}
          sx={{ minWidth: { xs: '100%', sm: 120 } }}
        />
      </Stack>
    </Stack>
  </Box>
);

interface DateRangeSectionProps {
  startDate: string;
  onStartDateChange: (value: string) => void;
  endDate: string;
  onEndDateChange: (value: string) => void;
  submitting: boolean;
}

const DateRangeSection: React.FC<DateRangeSectionProps> = ({
  startDate,
  onStartDateChange,
  endDate,
  onEndDateChange,
  submitting,
}) => (
  <Box>
    <Typography variant="h6" gutterBottom>
      Campaign Dates (Optional)
    </Typography>
    <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
      <TextField
        fullWidth
        label="Start Date"
        type="date"
        value={startDate}
        onChange={(e) => onStartDateChange(e.target.value)}
        disabled={submitting}
        InputLabelProps={{ shrink: true }}
      />
      <TextField
        fullWidth
        label="End Date"
        type="date"
        value={endDate}
        onChange={(e) => onEndDateChange(e.target.value)}
        disabled={submitting}
        InputLabelProps={{ shrink: true }}
      />
    </Stack>
  </Box>
);

interface ActionButtonsSectionProps {
  onBack: () => void;
  onSubmit: () => Promise<void>;
  isSubmitting: boolean;
  isFormValid: boolean;
}

const ActionButtonsSection: React.FC<ActionButtonsSectionProps> = ({ onBack, onSubmit, isSubmitting, isFormValid }) => (
  <Stack direction={{ xs: 'column-reverse', sm: 'row' }} spacing={2} justifyContent="flex-end">
    <Button onClick={onBack} disabled={isSubmitting} fullWidth={false} sx={{ minWidth: { xs: '100%', sm: 120 } }}>
      Cancel
    </Button>
    <Button
      onClick={() => {
        void onSubmit();
      }}
      variant="contained"
      disabled={!isFormValid || isSubmitting}
      startIcon={isSubmitting ? <CircularProgress size={16} /> : <SaveIcon />}
      fullWidth={false}
      sx={{ minWidth: { xs: '100%', sm: 120 } }}
    >
      {isSubmitting ? 'Creating...' : 'Create Campaign'}
    </Button>
  </Stack>
);

// ============================================================================
// Form Content Components
// ============================================================================

interface CampaignFormProps {
  setup: ReturnType<typeof useCreateCampaignPageSetup>;
}

const CampaignForm: React.FC<CampaignFormProps> = ({ setup }) => (
  <>
    <CatalogSection
      catalogId={setup.formState.catalogId}
      onCatalogChange={setup.formState.setCatalogId}
      catalogsLoading={setup.catalogsLoading}
      myCatalogs={setup.filteredMyCatalogs}
      filteredPublicCatalogs={setup.filteredPublicCatalogs}
    />

    <Divider />

    <CampaignNameYearSection
      campaignName={setup.formState.campaignName}
      onCampaignNameChange={setup.formState.setCampaignName}
      campaignYear={setup.formState.campaignYear}
      onCampaignYearChange={setup.formState.setCampaignYear}
      submitting={setup.formState.submitting}
    />

    <Divider />

    <UnitInfoSection
      unitType={setup.formState.unitType}
      onUnitTypeChange={setup.formState.setUnitType}
      unitNumber={setup.formState.unitNumber}
      onUnitNumberChange={setup.formState.setUnitNumber}
      city={setup.formState.city}
      onCityChange={setup.formState.setCity}
      state={setup.formState.state}
      onStateChange={setup.formState.setState}
      submitting={setup.formState.submitting}
      expanded={setup.formState.unitSectionExpanded}
      onExpandChange={setup.formState.setUnitSectionExpanded}
    />
  </>
);

// ============================================================================
// Main Component
// ============================================================================

export const CreateCampaignPage: React.FC = () => {
  const setup = useCreateCampaignPageSetup();
  const navigate = useNavigate();

  // Cleanup aria-hidden on mount
  useEffect(() => {
    const root = document.getElementById('root');
    if (root && root.getAttribute('aria-hidden') === 'true') {
      root.removeAttribute('aria-hidden');
    }
  }, []);

  const handleSubmitClick = async () => {
    await setup.handleSubmit();
  };

  return (
    <Container maxWidth="md" sx={{ py: 3 }}>
      <PageHeader
        title="Create New Campaign"
        backButton={{
          onClick: () => {
            void setup.navigate(-1);
          },
          label: 'Back',
          'aria-label': 'Back',
          disabled: setup.formState.submitting,
        }}
      />

      <Paper sx={{ p: { xs: 2, sm: 3 } }}>
        <Stack spacing={3}>
          {/* Profile Selection */}
          <ProfileSection
            profileId={setup.formState.profileId}
            onProfileChange={setup.formState.setProfileId}
            profiles={setup.profiles}
            profilesLoading={setup.profilesLoading}
            submitting={setup.formState.submitting}
          />

          <Divider />

          <CampaignForm setup={setup} />

          <Divider />

          <DateRangeSection
            startDate={setup.formState.startDate}
            onStartDateChange={setup.formState.setStartDate}
            endDate={setup.formState.endDate}
            onEndDateChange={setup.formState.setEndDate}
            submitting={setup.formState.submitting}
          />

          <Divider />

          {/* Action Buttons */}
          <ActionButtonsSection
            onBack={() => {
              void setup.navigate(-1);
            }}
            onSubmit={handleSubmitClick}
            isSubmitting={setup.formState.submitting}
            isFormValid={setup.isFormValid}
          />

          {/* Alternative path: join a unit campaign that already exists */}
          <Box sx={{ textAlign: 'center' }}>
            <Button
              variant="outlined"
              disabled={setup.formState.submitting}
              onClick={() => {
                void navigate('/join');
              }}
            >
              Join a Unit Campaign
            </Button>
          </Box>
        </Stack>
      </Paper>

      {/* Toast for feedback */}
      {setup.formState.toastMessage && (
        <Alert severity={setup.formState.toastMessage.severity} sx={{ mt: 2 }}>
          {setup.formState.toastMessage.message}
        </Alert>
      )}
    </Container>
  );
};
