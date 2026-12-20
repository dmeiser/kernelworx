import React from 'react';
import { TextField } from '@mui/material';
import type { SxProps, Theme } from '@mui/material';
import { CAMPAIGN_YEAR_MIN, CAMPAIGN_YEAR_MAX } from '../constants/campaign';

interface CampaignYearFieldProps {
  label: string;
  value: number;
  onChange: (value: number) => void;
  disabled?: boolean;
  sx?: SxProps<Theme>;
}

export const CampaignYearField: React.FC<CampaignYearFieldProps> = ({
  label,
  value,
  onChange,
  disabled = false,
  sx,
}) => (
  <TextField
    label={label}
    type="number"
    value={value}
    onChange={(e) => onChange(parseInt(e.target.value, 10))}
    required
    disabled={disabled}
    sx={sx}
    inputProps={{
      min: CAMPAIGN_YEAR_MIN,
      max: CAMPAIGN_YEAR_MAX,
      step: 1,
    }}
  />
);
