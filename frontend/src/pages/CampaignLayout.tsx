/**
 * CampaignLayout - Tabbed layout for campaign views
 *
 * Provides navigation between:
 * - Orders (default)
 * - Summary
 * - Reports
 * - Settings
 */

import React from 'react';
import { Routes, Route, Navigate, useParams, useNavigate, useLocation } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Button, Tabs, Tab } from '@mui/material';
import {
  ShoppingCart as OrdersIcon,
  Assessment as ReportsIcon,
  Settings as SettingsIcon,
  Summarize as SummaryIcon,
} from '@mui/icons-material';
import { OrdersPage } from './OrdersPage';
import { OrderEditorPage } from './OrderEditorPage';
import { ReportsPage } from './ReportsPage';
import { CampaignSettingsPage } from './CampaignSettingsPage';
import { CampaignSummaryPage } from './CampaignSummaryPage';
import { GET_CAMPAIGN, GET_PROFILE } from '../lib/graphql';
import { ensureProfileId, ensureCampaignId, toUrlId } from '../lib/ids';
import { formatDisplayDate } from '../lib/date-utils';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { PageHeader } from '../components/PageHeader';
import { NavBreadcrumbs } from '../components/NavBreadcrumbs';
import type { GqlCampaign, GqlSellerProfile } from '../types';

// --- Helper Functions ---

function decodeParam(encoded: string | undefined): string {
  return encoded ? decodeURIComponent(encoded) : '';
}

function getTabValue(pathname: string): string {
  const currentPath = pathname.split('/').pop() || '';
  const validTabs = ['orders', 'summary', 'reports', 'settings'];
  return validTabs.includes(currentPath) ? currentPath : 'orders';
}

function formatDateRange(startDate?: string, endDate?: string): string | null {
  if (!startDate && !endDate) return null;
  const start = startDate ? formatDisplayDate(startDate, { year: 'numeric', month: 'long', day: 'numeric' }) : '';
  const end = endDate ? ` - ${formatDisplayDate(endDate, { year: 'numeric', month: 'long', day: 'numeric' })}` : '';
  return `${start}${end}`;
}

// --- Sub-Components ---

interface CampaignBreadcrumbsProps {
  profileId: string;
  sellerName: string;
  campaignName: string;
  campaignYear: number;
  onNavigate: (path: string) => void;
}

const CampaignBreadcrumbs: React.FC<CampaignBreadcrumbsProps> = ({
  profileId,
  sellerName,
  campaignName,
  campaignYear,
  onNavigate,
}) => (
  <NavBreadcrumbs
    items={[
      { label: 'Scouts', onClick: () => onNavigate('/scouts') },
      { label: sellerName, onClick: () => onNavigate(`/scouts/${toUrlId(profileId)}/campaigns`) },
      { label: `${campaignName} ${campaignYear}` },
    ]}
  />
);

interface CampaignHeaderProps {
  campaign: GqlCampaign;
  onBack: () => void;
  onShowAndSell: () => void;
}

const CampaignHeader: React.FC<CampaignHeaderProps> = ({ campaign, onBack, onShowAndSell }) => {
  const dateRange = formatDateRange(campaign.startDate ?? undefined, campaign.endDate ?? undefined);

  return (
    <PageHeader
      title={`${campaign.campaignName} ${campaign.campaignYear}`}
      subtitle={dateRange ?? undefined}
      backButton={{ onClick: onBack, 'aria-label': 'Back to campaigns' }}
      action={
        <Button variant="outlined" onClick={onShowAndSell}>
          Show &amp; Sell
        </Button>
      }
    />
  );
};

interface CampaignTabsProps {
  tabValue: string;
  hasWritePermission: boolean;
  onTabChange: (event: React.SyntheticEvent, newValue: string) => void;
}

const CampaignTabs: React.FC<CampaignTabsProps> = ({ tabValue, hasWritePermission, onTabChange }) => (
  <Box sx={{ borderBottom: 1, borderColor: 'divider', mb: 3 }}>
    <Tabs value={tabValue} onChange={onTabChange}>
      <Tab label="Orders" value="orders" icon={<OrdersIcon />} iconPosition="start" />
      <Tab label="Summary" value="summary" icon={<SummaryIcon />} iconPosition="start" />
      <Tab label="Reports" value="reports" icon={<ReportsIcon />} iconPosition="start" />
      {hasWritePermission && <Tab label="Settings" value="settings" icon={<SettingsIcon />} iconPosition="start" />}
    </Tabs>
  </Box>
);

interface CampaignRoutesProps {
  isOwner: boolean;
}

const CampaignRoutes: React.FC<CampaignRoutesProps> = ({ isOwner }) => (
  <Routes>
    <Route path="orders/new" element={<OrderEditorPage />} />
    <Route path="orders/:orderId/edit" element={<OrderEditorPage />} />
    <Route path="orders" element={<OrdersPage />} />
    <Route path="summary" element={<CampaignSummaryPage />} />
    <Route path="reports" element={<ReportsPage />} />
    <Route path="settings" element={<CampaignSettingsPage isOwner={isOwner} />} />
    <Route path="/" element={<Navigate to="orders" replace />} />
    <Route path="*" element={<Navigate to="orders" replace />} />
  </Routes>
);

// --- Custom Hook ---

function getWritePermission(profile: GqlSellerProfile | undefined): boolean {
  if (!profile) return false;
  return profile.isOwner || profile.permissions?.includes('WRITE') || false;
}

function useCampaignQuery(dbCampaignId: string | null) {
  const result = useQuery<{ getCampaign: GqlCampaign }>(GET_CAMPAIGN, {
    variables: { campaignId: dbCampaignId },
    skip: !dbCampaignId,
  });

  return {
    campaign: result.data?.getCampaign,
    loading: result.loading,
    error: result.error,
  };
}

function useProfileQuery(dbProfileId: string | null) {
  const result = useQuery<{ getProfile: GqlSellerProfile }>(GET_PROFILE, {
    variables: { profileId: dbProfileId },
    skip: !dbProfileId,
  });

  return {
    profile: result.data?.getProfile,
    loading: result.loading,
  };
}

function useNavigationHandlers(profileId: string, campaignId: string) {
  const navigate = useNavigate();

  const handleTabChange = (_event: React.SyntheticEvent, newValue: string) => {
    const url = `/scouts/${toUrlId(profileId)}/campaigns/${toUrlId(campaignId)}/${newValue}`;
    void navigate(url);
  };

  const handleBack = () => {
    void navigate(`/scouts/${toUrlId(profileId)}/campaigns`);
  };

  const handleShowAndSell = () => {
    void navigate(`/campaigns/${encodeURIComponent(ensureCampaignId(campaignId) ?? '')}/opportunities`);
  };

  return { navigate, handleTabChange, handleBack, handleShowAndSell };
}

function useRouteParams() {
  const { profileId: encodedProfileId, campaignId: encodedCampaignId } = useParams<{
    profileId: string;
    campaignId: string;
  }>();
  const profileId = decodeParam(encodedProfileId);
  const campaignId = decodeParam(encodedCampaignId);
  return { profileId, campaignId };
}

// --- Content Component ---

interface CampaignContentProps {
  profileId: string;
  tabValue: string;
  campaign: GqlCampaign;
  profile: GqlSellerProfile | undefined;
  navHandlers: ReturnType<typeof useNavigationHandlers>;
}

const CampaignContent: React.FC<CampaignContentProps> = ({ profileId, tabValue, campaign, profile, navHandlers }) => (
  <Box>
    <CampaignBreadcrumbs
      profileId={profileId}
      sellerName={profile?.sellerName || 'Loading...'}
      campaignName={campaign.campaignName}
      campaignYear={campaign.campaignYear}
      onNavigate={(path) => {
        void navHandlers.navigate(path);
      }}
    />
    <CampaignHeader campaign={campaign} onBack={navHandlers.handleBack} onShowAndSell={navHandlers.handleShowAndSell} />
    <CampaignTabs
      tabValue={tabValue}
      hasWritePermission={getWritePermission(profile)}
      onTabChange={navHandlers.handleTabChange}
    />
    <CampaignRoutes isOwner={Boolean(profile?.isOwner)} />
  </Box>
);

// --- Main Component ---

export const CampaignLayout: React.FC = () => {
  const { profileId, campaignId } = useRouteParams();
  const tabValue = getTabValue(useLocation().pathname);

  const campaignQuery = useCampaignQuery(ensureCampaignId(campaignId));
  const profileQuery = useProfileQuery(ensureProfileId(profileId));
  const navHandlers = useNavigationHandlers(profileId, campaignId);

  if (campaignQuery.loading || profileQuery.loading) return <LoadingState />;
  if (campaignQuery.error || !campaignQuery.campaign) {
    return <ErrorAlert message="Campaign not found or you don't have access to this campaign." />;
  }

  return (
    <CampaignContent
      profileId={profileId}
      tabValue={tabValue}
      campaign={campaignQuery.campaign}
      profile={profileQuery.profile}
      navHandlers={navHandlers}
    />
  );
};
