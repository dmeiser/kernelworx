/**
 * UnitDetailPage - one scout unit's settings, access, payment methods, and
 * campaigns (Show & Sell, slice 2).
 *
 * Fetches GET_UNIT for the route's :unitId and renders the unit through MUI
 * tabs: Settings, Unit Admins & Invites, Payment Methods, and Campaigns.
 * Loading, load-error, and not-found states render before the tabs; every
 * section refreshes the page through the shared GET_UNIT refetch, which also
 * bumps the version the sections send as their expectedVersion.
 */

import React, { useState, type SyntheticEvent } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
import { Box, Tabs, Tab } from '@mui/material';
import {
  Settings as SettingsIcon,
  AdminPanelSettings as AccessIcon,
  Payment as PaymentIcon,
  Groups as CampaignsIcon,
} from '@mui/icons-material';

import { GET_UNIT } from '../lib/unitGraphql';
import { PageHeader } from '../components/PageHeader';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { UnitSettingsSection } from '../components/units/UnitSettingsSection';
import { UnitAccessSection } from '../components/units/UnitAccessSection';
import { UnitPaymentMethodsSection } from '../components/units/UnitPaymentMethodsSection';
import { UnitCampaignsSection } from '../components/units/UnitCampaignsSection';
import type { GqlUnitFieldsFragment } from '../types';

/** The four tab identifiers; the order here is the tab order on screen. */
type UnitTabValue = 'settings' | 'access' | 'payments' | 'campaigns';

/** Every section takes the same props: the unit and a refresh callback. */
type UnitSectionProps = {
  unit: GqlUnitFieldsFragment;
  onUnitChanged: () => void;
};

/** Tab value -> section component; all four sections share one props shape. */
const TAB_SECTIONS: Record<UnitTabValue, React.FC<UnitSectionProps>> = {
  settings: UnitSettingsSection,
  access: UnitAccessSection,
  payments: UnitPaymentMethodsSection,
  campaigns: UnitCampaignsSection,
};

/** Friendly page title: the unit's displayName, or "Type Number". */
const getUnitDisplayName = (unit: GqlUnitFieldsFragment): string =>
  unit.displayName?.trim() || `${unit.unitType} ${unit.unitNumber}`;

interface UnitNotFoundProps {
  unitId: string | undefined;
  onBack: () => void;
}

/** Rendered when GET_UNIT answers null (no such unit, or no access to it). */
const UnitNotFoundState: React.FC<UnitNotFoundProps> = ({ unitId, onBack }) => (
  <EmptyState
    title="Unit Not Found"
    message={`No unit with ID "${unitId ?? '(unknown)'}" exists, or you do not have access to it.`}
    actionLabel="Back to Units"
    onAction={onBack}
  />
);

interface UnitTabsProps {
  tabValue: UnitTabValue;
  onTabChange: (event: SyntheticEvent, newValue: string) => void;
}

/** The four section tabs. */
const UnitTabs: React.FC<UnitTabsProps> = ({ tabValue, onTabChange }) => (
  <Box sx={{ borderBottom: 1, borderColor: 'divider', mb: 3 }}>
    <Tabs value={tabValue} onChange={onTabChange}>
      <Tab label="Settings" value="settings" icon={<SettingsIcon />} iconPosition="start" />
      <Tab label="Unit Admins & Invites" value="access" icon={<AccessIcon />} iconPosition="start" />
      <Tab label="Payment Methods" value="payments" icon={<PaymentIcon />} iconPosition="start" />
      <Tab label="Campaigns" value="campaigns" icon={<CampaignsIcon />} iconPosition="start" />
    </Tabs>
  </Box>
);

export const UnitDetailPage: React.FC = () => {
  const { unitId } = useParams<{ unitId: string }>();
  const navigate = useNavigate();
  const [tabValue, setTabValue] = useState<UnitTabValue>('settings');

  const { data, loading, error, refetch } = useQuery<{ unit: GqlUnitFieldsFragment | null }>(GET_UNIT, {
    variables: { unitId },
    fetchPolicy: 'network-only',
  });

  if (loading) {
    return <LoadingState />;
  }

  if (error) {
    return <ErrorAlert message={`Failed to load unit: ${error.message}`} />;
  }

  const unit = data?.unit;

  if (!unit) {
    return (
      <UnitNotFoundState
        unitId={unitId}
        onBack={() => {
          void navigate('/units');
        }}
      />
    );
  }

  const handleTabChange = (_event: SyntheticEvent, newValue: string) => {
    setTabValue(newValue as UnitTabValue);
  };

  const ActiveSection = TAB_SECTIONS[tabValue];

  return (
    <Box>
      <PageHeader
        title={getUnitDisplayName(unit)}
        subtitle={`${unit.unitType} ${unit.unitNumber} · ${unit.city}, ${unit.state}`}
        backButton={{
          onClick: () => {
            void navigate('/units');
          },
          label: 'Back',
          'aria-label': 'Back to units',
        }}
      />
      <UnitTabs tabValue={tabValue} onTabChange={handleTabChange} />
      <ActiveSection unit={unit} onUnitChanged={() => { void refetch(); }} />
    </Box>
  );
};
