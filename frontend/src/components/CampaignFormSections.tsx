/**
 * Shared campaign-creation form sections used by both the standalone
 * CreateCampaignPage and the Unit Campaign join flow's create-and-join step.
 */

import React from 'react';
import { Box, Typography, Stack, TextField, Divider } from '@mui/material';
import { CampaignYearField } from './CampaignYearField';
import { CatalogSection, type CatalogOption } from './CatalogSection';
import { UnitInfoSection } from './UnitInfoSection';

export interface CampaignNameYearSectionProps {
  campaignName: string;
  onCampaignNameChange: (value: string) => void;
  campaignYear: number;
  onCampaignYearChange: (value: number) => void;
  submitting: boolean;
  nameTestId?: string;
}

export const CampaignNameYearSection: React.FC<CampaignNameYearSectionProps> = ({
  campaignName,
  onCampaignNameChange,
  campaignYear,
  onCampaignYearChange,
  submitting,
  nameTestId = 'campaign-name-input',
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
          slotProps={{ htmlInput: { 'data-testid': nameTestId } }}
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

export interface DateRangeSectionProps {
  startDate: string;
  onStartDateChange: (value: string) => void;
  endDate: string;
  onEndDateChange: (value: string) => void;
  submitting: boolean;
  disabled?: boolean;
}

export const DateRangeSection: React.FC<DateRangeSectionProps> = ({
  startDate,
  onStartDateChange,
  endDate,
  onEndDateChange,
  submitting,
  disabled = false,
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
        disabled={submitting || disabled}
        InputLabelProps={{ shrink: true }}
      />
      <TextField
        fullWidth
        label="End Date"
        type="date"
        value={endDate}
        onChange={(e) => onEndDateChange(e.target.value)}
        disabled={submitting || disabled}
        InputLabelProps={{ shrink: true }}
      />
    </Stack>
  </Box>
);

export interface ManualCampaignFieldsProps {
  catalogId: string;
  onCatalogChange: (id: string) => void;
  catalogsLoading: boolean;
  myCatalogs: CatalogOption[];
  filteredPublicCatalogs: CatalogOption[];
  campaignName: string;
  onCampaignNameChange: (name: string) => void;
  campaignYear: number;
  onCampaignYearChange: (year: number) => void;
  unitType: string;
  onUnitTypeChange: (type: string) => void;
  unitNumber: string;
  onUnitNumberChange: (number: string) => void;
  city: string;
  onCityChange: (city: string) => void;
  state: string;
  onStateChange: (state: string) => void;
  unitSectionExpanded: boolean;
  onUnitSectionExpandedChange: (expanded: boolean) => void;
  submitting: boolean;
  catalogTestId?: string;
  nameTestId?: string;
}

export const ManualCampaignFields: React.FC<ManualCampaignFieldsProps> = ({
  catalogId,
  onCatalogChange,
  catalogsLoading,
  myCatalogs,
  filteredPublicCatalogs,
  campaignName,
  onCampaignNameChange,
  campaignYear,
  onCampaignYearChange,
  unitType,
  onUnitTypeChange,
  unitNumber,
  onUnitNumberChange,
  city,
  onCityChange,
  state,
  onStateChange,
  unitSectionExpanded,
  onUnitSectionExpandedChange,
  submitting,
  catalogTestId,
  nameTestId,
}) => (
  <>
    <CatalogSection
      catalogId={catalogId}
      onCatalogChange={onCatalogChange}
      catalogsLoading={catalogsLoading}
      myCatalogs={myCatalogs}
      filteredPublicCatalogs={filteredPublicCatalogs}
      testId={catalogTestId}
      disabled={submitting}
    />

    <Divider />

    <CampaignNameYearSection
      campaignName={campaignName}
      onCampaignNameChange={onCampaignNameChange}
      campaignYear={campaignYear}
      onCampaignYearChange={onCampaignYearChange}
      submitting={submitting}
      nameTestId={nameTestId}
    />

    <Divider />

    <UnitInfoSection
      unitType={unitType}
      onUnitTypeChange={onUnitTypeChange}
      unitNumber={unitNumber}
      onUnitNumberChange={onUnitNumberChange}
      city={city}
      onCityChange={onCityChange}
      state={state}
      onStateChange={onStateChange}
      submitting={submitting}
      expanded={unitSectionExpanded}
      onExpandChange={onUnitSectionExpandedChange}
    />
  </>
);
