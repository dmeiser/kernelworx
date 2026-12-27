/**
 * ScoutCampaignsPage - List all campaigns for a specific scout profile
 */

import React from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Typography, Box, Button, Grid, Divider } from '@mui/material';
import { Add as AddIcon } from '@mui/icons-material';
import { CampaignCard } from '../components/CampaignCard';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { PageHeader } from '../components/PageHeader';
import { NavBreadcrumbs } from '../components/NavBreadcrumbs';
import { GET_PROFILE, LIST_CAMPAIGNS_BY_PROFILE } from '../lib/graphql';
import { ensureProfileId } from '../lib/ids';
import type { GqlCampaign, GqlSellerProfile } from '../types';

/* eslint-disable complexity */

// Use SellerProfile with only the fields we need
type Profile = Pick<GqlSellerProfile, 'profileId' | 'sellerName' | 'isOwner' | 'permissions'>;

// --- Helper Functions ---

function getDecodedProfileId(encodedProfileId: string | undefined): string {
  return encodedProfileId ? decodeURIComponent(encodedProfileId) : '';
}

// Separate campaigns into active and inactive
function separateCampaigns(campaigns: GqlCampaign[]): { active: GqlCampaign[]; inactive: GqlCampaign[] } {
  const active: GqlCampaign[] = [];
  const inactive: GqlCampaign[] = [];

  for (const campaign of campaigns) {
    if (campaign.isActive === false) {
      inactive.push(campaign);
    } else {
      active.push(campaign);
    }
  }

  return { active, inactive };
}

function canEditProfile(profile: Profile | undefined): boolean {
  if (!profile) return false;
  return (profile.isOwner ?? false) || (profile.permissions?.includes('WRITE') ?? false);
}

// --- Sub-Components ---

const ProfileNotFoundState: React.FC = () => (
  <ErrorAlert message="Profile not found or you don't have access to this profile." />
);

interface PageBreadcrumbsProps {
  sellerName: string | undefined;
  onNavigateBack: () => void;
}

const PageBreadcrumbs: React.FC<PageBreadcrumbsProps> = ({ sellerName, onNavigateBack }) => (
  <NavBreadcrumbs items={[{ label: 'Profiles', onClick: onNavigateBack }, { label: sellerName || 'Loading...' }]} />
);

interface CampaignsGridProps {
  campaigns: GqlCampaign[];
  profileId: string;
  sectionTitle?: string;
}

const CampaignsGrid: React.FC<CampaignsGridProps> = ({ campaigns, profileId, sectionTitle }) => {
  if (campaigns.length === 0) return null;
  return (
    <Box>
      {sectionTitle && (
        <Typography variant="h6" gutterBottom>
          {sectionTitle}
        </Typography>
      )}
      <Grid container spacing={2}>
        {campaigns.map((campaign) => (
          <Grid key={campaign.campaignId} size={{ xs: 12, sm: 6, md: 4 }}>
            <CampaignCard
              campaignId={campaign.campaignId}
              campaignName={campaign.campaignName}
              campaignYear={campaign.campaignYear}
              isActive={campaign.isActive ?? true}
              totalOrders={campaign.totalOrders ?? undefined}
              totalRevenueCents={campaign.totalRevenueCents ?? undefined}
              profileId={profileId}
            />
          </Grid>
        ))}
      </Grid>
    </Box>
  );
};

// --- Custom Hooks for Data Fetching ---

function useProfileData(dbProfileId: string) {
  const { data, loading, error } = useQuery<{ getProfile: Profile }>(GET_PROFILE, {
    variables: { profileId: dbProfileId },
    skip: !dbProfileId,
  });
  return {
    profile: data?.getProfile,
    profileLoading: loading,
    profileError: error,
  };
}

function useCampaignsData(dbProfileId: string) {
  const { data, loading, error, refetch } = useQuery<{
    listCampaignsByProfile: { campaigns: GqlCampaign[] };
  }>(LIST_CAMPAIGNS_BY_PROFILE, {
    variables: { profileId: dbProfileId },
    skip: !dbProfileId,
  });
  return {
    campaigns: data?.listCampaignsByProfile.campaigns || [],
    campaignsLoading: loading,
    campaignsError: error,
    refetchCampaigns: refetch,
  };
}

// --- Main Component ---

// --- Page Content Component ---

interface ScoutCampaignsContentProps {
  profile: Profile | undefined;
  profileId: string;
  campaigns: GqlCampaign[];
  loading: boolean;
  error: ReturnType<typeof useQuery>['error'];
}

const ScoutCampaignsContent: React.FC<ScoutCampaignsContentProps> = ({
  profile,
  profileId,
  campaigns,
  loading,
  error,
}) => {
  const navigate = useNavigate();

  const canEdit = canEditProfile(profile);
  const handleNavigateBack = () => {
    void navigate('/scouts');
  };
  const handleCreateClick = () => {
    void navigate('/create-campaign');
  };

  const { active, inactive } = separateCampaigns(campaigns);
  const showDivider = active.length > 0 && inactive.length > 0;

  return (
    <Box>
      <PageBreadcrumbs sellerName={profile?.sellerName} onNavigateBack={handleNavigateBack} />
      <PageHeader
        title={profile?.sellerName ?? 'Loading…'}
        subtitle="Sales Campaigns"
        backButton={{ onClick: handleNavigateBack, 'aria-label': 'Back to profiles' }}
        action={
          canEdit && (
            <Button variant="contained" startIcon={<AddIcon />} onClick={handleCreateClick}>
              New Campaign
            </Button>
          )
        }
      />
      {error && <ErrorAlert message={`Failed to load campaigns: ${error.message}`} />}
      <CampaignsGrid
        campaigns={active}
        profileId={profileId}
        sectionTitle={inactive.length > 0 ? 'Active Campaigns' : undefined}
      />
      {showDivider && <Divider sx={{ my: 4 }} />}
      <CampaignsGrid campaigns={inactive} profileId={profileId} sectionTitle="Inactive Campaigns" />
      {!loading && campaigns.length === 0 && (
        <EmptyState
          title="No Sales Campaigns Yet"
          message={
            canEdit
              ? 'Click "New Campaign" to create your first campaign for this Scout.'
              : 'No sales campaigns have been created for this profile yet.'
          }
        />
      )}
    </Box>
  );
};

// --- Combined Page Data Hook ---

interface ScoutCampaignsPageData {
  profile: Profile | undefined;
  campaigns: GqlCampaign[];
  loading: boolean;
  error: ReturnType<typeof useQuery>['error'];
}

function useScoutCampaignsPageData(dbProfileId: string): ScoutCampaignsPageData {
  const { profile, profileLoading, profileError } = useProfileData(dbProfileId);
  const { campaigns, campaignsLoading, campaignsError } = useCampaignsData(dbProfileId);

  return {
    profile,
    campaigns,
    loading: profileLoading || campaignsLoading,
    error: profileError || campaignsError,
  };
}

// --- Early Return Helper ---

function shouldShowLoading(loading: boolean, profile: Profile | undefined): boolean {
  return loading && !profile;
}

function shouldShowNotFound(profileId: string, loading: boolean, profile: Profile | undefined): boolean {
  return !profileId || (!loading && !profile);
}

export const ScoutCampaignsPage: React.FC = () => {
  const { profileId: encodedProfileId } = useParams<{ profileId: string }>();
  const profileId = getDecodedProfileId(encodedProfileId);
  const dbProfileId = ensureProfileId(profileId);

  const { profile, campaigns, loading, error } = useScoutCampaignsPageData(dbProfileId ?? '');

  if (shouldShowLoading(loading, profile)) return <LoadingState />;
  if (shouldShowNotFound(profileId, loading, profile)) return <ProfileNotFoundState />;

  return (
    <ScoutCampaignsContent
      profile={profile}
      profileId={profileId}
      campaigns={campaigns}
      loading={loading}
      error={error}
    />
  );
};
