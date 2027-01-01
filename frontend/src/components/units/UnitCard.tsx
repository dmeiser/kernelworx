/**
 * UnitCard component - display a single scout unit with its latest campaign.
 *
 * Mirrors the ProfileCard (My Scouts) visual hierarchy: an icon + identity
 * header, a type/number/city/state metadata line, an admin-count chip, and an
 * optional latest-campaign block above a vertical stack of direct actions
 * (View Latest Campaign, View All Campaigns, Unit Settings). The featured
 * campaign is chosen by `selectLatestUnitCampaign`: active campaigns first,
 * then the highest campaign year, then the newest createdAt, then the
 * unitCampaignId descending - a pure, deterministic pick that never mutates
 * the input array.
 */

import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Card, CardContent, CardActions, Typography, Button, Chip, Stack, Box } from '@mui/material';
import {
  Groups as GroupsIcon,
  Visibility as ViewIcon,
  Settings as SettingsIcon,
  Campaign as CampaignIcon,
} from '@mui/icons-material';
import { toUnitCampaignUrlId } from '../../lib/ids';
import type { GqlUnitFieldsFragment } from '../../types';

/** A unit-campaign row as embedded in the UnitFields fragment. */
export type UnitCampaign = GqlUnitFieldsFragment['campaigns'][number];

/** Active campaigns sort before inactive ones. */
const compareActiveFirst = (a: UnitCampaign, b: UnitCampaign): number => {
  if (a.isActive === b.isActive) {
    return 0;
  }
  return a.isActive ? -1 : 1;
};

/** Higher campaign year wins. */
const compareYearDesc = (a: UnitCampaign, b: UnitCampaign): number => b.campaignYear - a.campaignYear;

/** Newer createdAt wins (ISO-8601 strings sort chronologically). */
const compareCreatedAtDesc = (a: UnitCampaign, b: UnitCampaign): number =>
  b.createdAt.localeCompare(a.createdAt);

/** Lexicographically larger unitCampaignId wins (final deterministic tie-break). */
const compareUnitCampaignIdDesc = (a: UnitCampaign, b: UnitCampaign): number =>
  b.unitCampaignId.localeCompare(a.unitCampaignId);

/** Deterministic campaign order: active first, then year desc, createdAt desc, id desc. */
const compareCampaigns = (a: UnitCampaign, b: UnitCampaign): number => {
  const byActive = compareActiveFirst(a, b);
  if (byActive !== 0) {
    return byActive;
  }
  const byYear = compareYearDesc(a, b);
  if (byYear !== 0) {
    return byYear;
  }
  const byCreated = compareCreatedAtDesc(a, b);
  if (byCreated !== 0) {
    return byCreated;
  }
  return compareUnitCampaignIdDesc(a, b);
};

/** Friendly name for a unit: its displayName, or "Type Number" fallback. */
// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export const getUnitDisplayName = (unit: GqlUnitFieldsFragment): string =>
  unit.displayName?.trim() || `${unit.unitType} ${unit.unitNumber}`;

/**
 * The campaign to feature on a unit card: active campaigns first, then the
 * highest campaign year, then the newest createdAt, then the unitCampaignId
 * descending. Pure and deterministic; returns undefined for an empty list.
 */
// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export const selectLatestUnitCampaign = (campaigns: ReadonlyArray<UnitCampaign>): UnitCampaign | undefined => {
  if (campaigns.length === 0) {
    return undefined;
  }
  return campaigns.reduce((best, candidate) => (compareCampaigns(candidate, best) < 0 ? candidate : best));
};

interface UnitActionsProps {
  latestCampaign?: UnitCampaign;
  onViewAll: () => void;
  onViewLatest?: () => void;
  onSettings: () => void;
}

/** The card's stacked direct actions, mirroring ProfileCard's ProfileActions. */
const UnitActions: React.FC<UnitActionsProps> = ({ latestCampaign, onViewAll, onViewLatest, onSettings }) => (
  <CardActions sx={{ pt: 0, flexDirection: 'column', gap: 1, '& > :not(style) ~ :not(style)': { ml: 0 } }}>
    {latestCampaign && onViewLatest && (
      <Button fullWidth size="small" variant="contained" startIcon={<CampaignIcon />} onClick={onViewLatest}>
        View Latest Campaign
      </Button>
    )}
    <Button
      fullWidth
      size="small"
      variant={latestCampaign ? 'outlined' : 'contained'}
      startIcon={<ViewIcon />}
      onClick={onViewAll}
    >
      View All Campaigns
    </Button>
    <Button fullWidth size="small" variant="outlined" color="primary" startIcon={<SettingsIcon />} onClick={onSettings}>
      Unit Settings
    </Button>
  </CardActions>
);

interface UnitCardProps {
  unit: GqlUnitFieldsFragment;
}

/** One unit card: identity, location, admin count, latest campaign, and actions. */
export const UnitCard: React.FC<UnitCardProps> = ({ unit }) => {
  const navigate = useNavigate();
  const latestCampaign = selectLatestUnitCampaign(unit.campaigns);
  const adminLabel = `${unit.adminCount} ${unit.adminCount === 1 ? 'admin' : 'admins'}`;
  const basePath = `/units/${encodeURIComponent(unit.unitId)}`;

  const handleViewAllCampaigns = () => {
    void navigate(`${basePath}/campaigns`);
  };

  const handleSettings = () => {
    void navigate(`${basePath}/settings`);
  };

  const handleViewLatestCampaign = latestCampaign
    ? () => {
        void navigate(
          `${basePath}/campaigns/${encodeURIComponent(toUnitCampaignUrlId(latestCampaign.unitCampaignId))}`,
        );
      }
    : undefined;

  return (
    <Card
      elevation={0}
      sx={{
        height: '100%',
        display: 'flex',
        flexDirection: 'column',
        transition: (theme) =>
          theme.transitions.create(['box-shadow', 'transform'], {
            duration: theme.transitions.duration.standard,
          }),
        '&:hover': {
          boxShadow: (theme) => theme.shadows[2],
          transform: 'translateY(-2px)',
        },
      }}
    >
      <CardContent sx={{ flexGrow: 1 }}>
        <Stack direction="row" spacing={2} alignItems="flex-start" mb={0.25} flexWrap="wrap">
          <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
            <GroupsIcon color="primary" sx={{ fontSize: 40 }} />
          </Box>
          <Box flexGrow={1} sx={{ minWidth: 0 }}>
            <Typography variant="h5" component="h3" sx={{ fontWeight: 600, mb: 0.5, wordBreak: 'break-word' }}>
              {getUnitDisplayName(unit)}
            </Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
              {unit.unitType} {unit.unitNumber} · {unit.city}, {unit.state}
            </Typography>
            <Stack direction="row" spacing={1} flexWrap="wrap">
              <Chip label={adminLabel} color="primary" size="small" />
            </Stack>
            {latestCampaign && (
              <Box mt={1.5}>
                <Typography variant="body2" color="text.secondary" gutterBottom>
                  Latest Campaign:
                </Typography>
                <Typography variant="body2" sx={{ fontWeight: 500 }}>
                  {latestCampaign.campaignName} ({latestCampaign.campaignYear})
                </Typography>
              </Box>
            )}
          </Box>
        </Stack>
      </CardContent>
      <UnitActions
        latestCampaign={latestCampaign}
        onViewAll={handleViewAllCampaigns}
        onViewLatest={handleViewLatestCampaign}
        onSettings={handleSettings}
      />
    </Card>
  );
};