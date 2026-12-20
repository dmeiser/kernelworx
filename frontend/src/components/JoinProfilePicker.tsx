import React from 'react';
import { MenuItem, TextField } from '@mui/material';
export interface JoinableProfile {
  profileId: string;
  sellerName: string;
  latestCampaign?: { campaignId?: string | null; campaignName?: string | null } | null;
}

function profileLabel(profile: JoinableProfile): string {
  const campaign = profile.latestCampaign?.campaignName;
  if (!campaign) return `${profile.sellerName} · no campaign yet`;
  return `${profile.sellerName} · ${campaign}`;
}

interface JoinProfilePickerProps {
  profiles: JoinableProfile[];
  value: string;
  onChange: (profileId: string) => void;
  disabled?: boolean;
}

export const JoinProfilePicker: React.FC<JoinProfilePickerProps> = ({ profiles, value, onChange, disabled }) => (
  <TextField
    select
    label="Scout profile"
    value={value}
    onChange={(event) => onChange(event.target.value)}
    disabled={disabled}
    helperText="Only profiles you own or hold write access on can join."
    data-testid="join-profile"
  >
    {profiles.map((profile) => (
      <MenuItem
        key={profile.profileId}
        value={profile.profileId}
        disabled={!profile.latestCampaign?.campaignId}
        data-testid={`join-profile-option-${profile.profileId}`}
      >
        {profileLabel(profile)}
      </MenuItem>
    ))}
    {profiles.length === 0 && (
      <MenuItem value="" disabled data-testid="join-profile-empty">
        No Scout profiles found
      </MenuItem>
    )}
  </TextField>
);
