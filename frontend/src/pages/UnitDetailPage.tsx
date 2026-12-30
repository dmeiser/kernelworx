/**
 * UnitDetailPage - one scout unit's settings, access, payment methods, and
 * campaigns (Show & Sell, slice 2).
 *
 * Fetches GET_UNIT for the route's :unitId and renders the unit through MUI
 * tabs: Settings, Unit Admins & Invites, Payment Methods, and Campaigns.
 * The active tab is persisted in the ?tab= URL search parameter, so a hard
 * refresh or a shared link lands on the exact tab. Loading, load-error, and
 * not-found states render before the tabs; every section refreshes the page
 * through the shared GET_UNIT refetch, which also bumps the version the
 * sections send as their expectedVersion.
 */

import React, { useEffect, useState, type SyntheticEvent } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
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

/** The valid ?tab= values; the first is the fallback for missing/invalid ones. */
const UNIT_TAB_VALUES = ['settings', 'access', 'payments', 'campaigns'] as const;

/** The tab from the URL: a valid ?tab= value, else the settings fallback. */
const parseUnitTab = (raw: string | null): UnitTabValue =>
  UNIT_TAB_VALUES.find((value) => value === raw) ?? 'settings';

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
    <Tabs value={tabValue} onChange={onTabChange} variant="scrollable" scrollButtons="auto">
      <Tab label="Settings" value="settings" icon={<SettingsIcon />} iconPosition="start" />
      <Tab label="Unit Admins & Invites" value="access" icon={<AccessIcon />} iconPosition="start" />
      <Tab label="Payment Methods" value="payments" icon={<PaymentIcon />} iconPosition="start" />
      <Tab label="Campaigns" value="campaigns" icon={<CampaignsIcon />} iconPosition="start" />
    </Tabs>
  </Box>
);

const getErrorText = (err: unknown, fallback: string): string =>
  err instanceof Error && err.message ? err.message : fallback;

const getBackgroundError = (refetchError: string | null, queryError: Error | undefined): string | null =>
  refetchError ?? queryError?.message ?? null;

const RefreshErrorBanner: React.FC<{ message: string | null }> = ({ message }) =>
  message ? <ErrorAlert message={`Failed to refresh unit: ${message}`} /> : null;

interface UnitDetailStateViewProps {
  unitId: string | undefined;
  loading: boolean;
  error: Error | undefined;
  unit: GqlUnitFieldsFragment | null | undefined;
  onBack: () => void;
}

const getUnitInitialState = ({
  unitId,
  loading,
  error,
  unit,
  onBack,
}: UnitDetailStateViewProps): React.ReactNode | null => {
  if (unit) {
    return null;
  }
  if (loading) {
    return <LoadingState />;
  }
  if (error) {
    return <ErrorAlert message={`Failed to load unit: ${error.message}`} />;
  }
  return <UnitNotFoundState unitId={unitId} onBack={onBack} />;
};

export const UnitDetailPage: React.FC = () => {
  const { unitId } = useParams<{ unitId: string }>();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [refetchError, setRefetchError] = useState<string | null>(null);

  const { data, loading, error, refetch } = useQuery<{ unit: GqlUnitFieldsFragment | null }>(GET_UNIT, {
    variables: { unitId },
    fetchPolicy: 'network-only',
  });

  useEffect(() => {
    setRefetchError(null);
  }, [unitId]);

  const unit = data?.unit;
  const goToUnits = () => {
    void navigate('/units');
  };
  const initialState = getUnitInitialState({ unitId, loading, error, unit, onBack: goToUnits });
  if (initialState || !unit) {
    return initialState;
  }

  // The tab lives in the URL (?tab=...) so refreshes and links preserve it;
  // any other query parameters survive the update untouched.
  const handleTabChange = (_event: SyntheticEvent, newValue: string) => {
    const nextParams = new URLSearchParams(searchParams);
    nextParams.set('tab', newValue);
    setSearchParams(nextParams);
  };

  const handleUnitChanged = () => {
    setRefetchError(null);
    void refetch().catch((err: unknown) => {
      setRefetchError(getErrorText(err, 'Failed to refresh unit.'));
    });
  };

  const tabValue = parseUnitTab(searchParams.get('tab'));
  const ActiveSection = TAB_SECTIONS[tabValue];

  return (
    <Box>
      <PageHeader
        title={getUnitDisplayName(unit)}
        subtitle={`${unit.unitType} ${unit.unitNumber} · ${unit.city}, ${unit.state}`}
        backButton={{ onClick: goToUnits, label: 'Back', 'aria-label': 'Back to units' }}
      />
      <RefreshErrorBanner message={getBackgroundError(refetchError, error)} />
      <UnitTabs tabValue={tabValue} onTabChange={handleTabChange} />
      <ActiveSection unit={unit} onUnitChanged={handleUnitChanged} />
    </Box>
  );
};
