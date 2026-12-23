import React from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { useApolloClient, useQuery } from '@apollo/client/react';
import {
  AppBar,
  Box,
  Toolbar,
  Typography,
  IconButton,
  Button,
  Drawer,
  List,
  ListItemText,
  ListItemButton,
  ListItemIcon,
  Container,
  useMediaQuery,
  useTheme,
  Divider,
} from '@mui/material';
import MenuIcon from '@mui/icons-material/Menu';
import HomeIcon from '@mui/icons-material/Home';
import PersonIcon from '@mui/icons-material/Person';
import SettingsIcon from '@mui/icons-material/Settings';
import AdminPanelSettingsIcon from '@mui/icons-material/AdminPanelSettings';
import InventoryIcon from '@mui/icons-material/Inventory';
import LogoutIcon from '@mui/icons-material/Logout';
import CardGiftcardIcon from '@mui/icons-material/CardGiftcard';
import AssessmentIcon from '@mui/icons-material/Assessment';
import CampaignIcon from '@mui/icons-material/Campaign';
import PaymentIcon from '@mui/icons-material/Payment';
import GroupWorkIcon from '@mui/icons-material/GroupWork';
import EventAvailableIcon from '@mui/icons-material/EventAvailable';
import { useAuth } from '../contexts/AuthContext';
import {
  isIdentityComplete,
  isIdentitySettled,
  readableProfiles,
  scoutReportPath,
  scoutSignupsPath,
  SHOW_SELL_BASE,
} from '../lib/units';
import { tokenConnectionFetcher } from '../lib/tokenConnection';
import { loadReportDataset } from '../lib/reportLoader';
import { Toast } from './Toast';
import { Outlet } from 'react-router-dom';
import { LIST_MY_PROFILES, LIST_MY_SHARED_CAMPAIGNS, LIST_MY_SHARES_SUMMARY, LIST_SCOUT_CAMPAIGN_JOINS } from '../lib/graphql';
import { brand, displayFont } from '../lib/theme';
import type {
  GqlListMyProfilesQuery,
  GqlListMySharesSummaryQuery,
  GqlListScoutCampaignJoinsQuery,
} from '../types/graphql-generated';

const DRAWER_WIDTH = 240;

const drawerPaperSx = {
  width: DRAWER_WIDTH,
  boxSizing: 'border-box',
  backgroundColor: brand.background.container,
  borderRight: `1px solid ${brand.border.main}`,
};

const navItemSx = {
  borderRadius: brand.radius.md,
  color: brand.text.primary,
  mx: 1,
  px: 1.5,
  '& .MuiListItemIcon-root': {
    color: brand.text.secondary,
    minWidth: 36,
  },
  '&:hover': {
    backgroundColor: brand.fill.tertiary,
  },
  '&.Mui-selected': {
    backgroundColor: brand.primary[9],
    color: '#ffffff',
    '& .MuiListItemIcon-root': {
      color: '#ffffff',
    },
    '& .MuiListItemText-primary': {
      color: '#ffffff',
      fontWeight: 600,
    },
  },
  '&.Mui-selected:hover': {
    backgroundColor: brand.primary[7],
  },
};

const adminNavItemSx = {
  borderRadius: brand.radius.md,
  color: brand.error.text,
  mx: 1,
  px: 1.5,
  '& .MuiListItemIcon-root': {
    color: brand.error.text,
    minWidth: 36,
  },
  '&:hover': {
    backgroundColor: brand.error.bg,
  },
  '&.Mui-selected': {
    backgroundColor: brand.error.bg,
    color: brand.error.text,
    '& .MuiListItemIcon-root': {
      color: brand.error.text,
    },
  },
};

const sectionDividerSx = {
  my: 1.5,
  mx: 2,
  borderColor: brand.border.secondary,
};

interface ScoutSignupsNavItem {
  key: string;
  label: string;
  path: string;
  testId: string;
}

const DrawerContent: React.FC<{
  onNavigate: (path: string) => void;
  isActive: (path: string) => boolean;
  hasSharedCampaigns: boolean;
  scoutSignupsItems: readonly ScoutSignupsNavItem[];
  scoutReportPath: string | null;
  isAdmin: boolean;
  displayName: string;
  onLogout: () => void;
}> = ({ onNavigate, isActive, hasSharedCampaigns, scoutSignupsItems, scoutReportPath, isAdmin, displayName, onLogout }) => (
  <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
    <Toolbar />
    <Divider sx={{ borderColor: brand.border.secondary }} />
    <List sx={{ flexGrow: 1, pt: 1 }}>
      <ListItemButton onClick={() => onNavigate('/home')} selected={isActive('/home')} sx={navItemSx}>
        <ListItemIcon>
          <HomeIcon />
        </ListItemIcon>
        <ListItemText primary="Home" />
      </ListItemButton>
      <ListItemButton onClick={() => onNavigate('/scouts')} selected={isActive('/scouts')} sx={navItemSx}>
        <ListItemIcon>
          <PersonIcon />
        </ListItemIcon>
        <ListItemText primary="My Scouts" />
      </ListItemButton>
      <ListItemButton onClick={() => onNavigate('/catalogs')} selected={isActive('/catalogs')} sx={navItemSx}>
        <ListItemIcon>
          <InventoryIcon />
        </ListItemIcon>
        <ListItemText primary="Catalogs" />
      </ListItemButton>
      <ListItemButton
        onClick={() => onNavigate('/payment-methods')}
        selected={isActive('/payment-methods')}
        sx={navItemSx}
      >
        <ListItemIcon>
          <PaymentIcon />
        </ListItemIcon>
        <ListItemText primary="Payment Methods" />
      </ListItemButton>

      <Divider sx={sectionDividerSx} />

      <ListItemButton
        onClick={() => onNavigate('/shared-campaigns')}
        selected={isActive('/shared-campaigns')}
        sx={navItemSx}
      >
        <ListItemIcon>
          <CampaignIcon />
        </ListItemIcon>
        <ListItemText primary="Shared Campaigns" />
      </ListItemButton>
      {hasSharedCampaigns && (
        <ListItemButton
          onClick={() => onNavigate('/campaign-reports')}
          selected={isActive('/campaign-reports')}
          sx={navItemSx}
        >
          <ListItemIcon>
            <AssessmentIcon />
          </ListItemIcon>
          <ListItemText primary="Campaign Reports" />
        </ListItemButton>
      )}
      <ListItemButton onClick={() => onNavigate('/accept-invite')} selected={isActive('/accept-invite')} sx={navItemSx}>
        <ListItemIcon>
          <CardGiftcardIcon />
        </ListItemIcon>
        <ListItemText primary="Accept Invite" />
      </ListItemButton>

      <Divider sx={sectionDividerSx} />
      <ListItemButton
        onClick={() => onNavigate(`${SHOW_SELL_BASE}/units`)}
        selected={isActive(`${SHOW_SELL_BASE}/units`)}
        sx={navItemSx}
        data-testid="nav-units"
      >
        <ListItemIcon>
          <GroupWorkIcon />
        </ListItemIcon>
        <ListItemText primary="Units" />
      </ListItemButton>
      <ListItemButton
        onClick={() => onNavigate(`${SHOW_SELL_BASE}/join`)}
        selected={isActive(`${SHOW_SELL_BASE}/join`)}
        sx={navItemSx}
        data-testid="nav-join-campaign"
      >
        <ListItemIcon>
          <CardGiftcardIcon />
        </ListItemIcon>
        <ListItemText primary="Join a Campaign" />
      </ListItemButton>
      {scoutSignupsItems.map((item) => (
        <ListItemButton
          key={item.key}
          onClick={() => onNavigate(item.path)}
          selected={isActive(item.path)}
          sx={navItemSx}
          data-testid={item.testId}
        >
          <ListItemIcon>
            <EventAvailableIcon />
          </ListItemIcon>
          <ListItemText primary={item.label} />
        </ListItemButton>
      ))}
      {scoutReportPath && (
        <ListItemButton
          onClick={() => onNavigate(scoutReportPath)}
          selected={isActive(scoutReportPath)}
          sx={navItemSx}
          data-testid="nav-scout-report"
        >
          <ListItemIcon>
            <AssessmentIcon />
          </ListItemIcon>
          <ListItemText primary="Scout report" />
        </ListItemButton>
      )}

      <Divider sx={sectionDividerSx} />

      <ListItemButton onClick={() => onNavigate('/settings')} selected={isActive('/settings')} sx={navItemSx}>
        <ListItemIcon>
          <SettingsIcon />
        </ListItemIcon>
        <ListItemText primary="Settings" />
      </ListItemButton>

      {isAdmin && (
        <>
          <Divider sx={sectionDividerSx} />
          <ListItemButton onClick={() => onNavigate('/admin')} selected={isActive('/admin')} sx={adminNavItemSx}>
            <ListItemIcon>
              <AdminPanelSettingsIcon />
            </ListItemIcon>
            <ListItemText primary="Admin Console" />
          </ListItemButton>
        </>
      )}
    </List>

    <Divider sx={{ borderColor: brand.border.secondary }} />
    <Box sx={{ p: 2 }}>
      <ListItemButton
        onClick={onLogout}
        sx={{
          borderRadius: brand.radius.md,
          color: brand.text.secondary,
          px: 1.5,
          '&:hover': {
            backgroundColor: brand.fill.tertiary,
            color: brand.error.main,
          },
        }}
      >
        <ListItemIcon sx={{ color: 'inherit', minWidth: 36 }}>
          <LogoutIcon />
        </ListItemIcon>
        <ListItemText
          primary="Sign out"
          secondary={displayName}
          primaryTypographyProps={{ fontWeight: 600 }}
          secondaryTypographyProps={{ noWrap: true }}
        />
      </ListItemButton>
    </Box>
  </Box>
);

export const AppLayout: React.FC<{ children?: React.ReactNode }> = ({ children }) => {
  const { account, logout, isAdmin } = useAuth();
  const [mobileDrawerOpen, setMobileDrawerOpen] = React.useState(false);
  const navigate = useNavigate();
  const location = useLocation();
  const theme = useTheme();
  const isDesktop = useMediaQuery(theme.breakpoints.up('md'));

  const { data: campaignsData } = useQuery<{
    listMySharedCampaigns: { sharedCampaignCode: string; isActive: boolean }[];
  }>(LIST_MY_SHARED_CAMPAIGNS, {
    fetchPolicy: 'cache-first',
  });

  const hasSharedCampaigns = React.useMemo(
    () => (campaignsData?.listMySharedCampaigns?.filter((c: { isActive: boolean }) => c.isActive)?.length ?? 0) > 0,
    [campaignsData],
  );
  const scoutNav = useScoutNavigation();

  const toggleMobileDrawer = React.useCallback(() => setMobileDrawerOpen((open) => !open), []);

  const handleNavigation = React.useCallback(
    (path: string) => {
      void navigate(path);
      if (!isDesktop) {
        setMobileDrawerOpen(false);
      }
    },
    [navigate, isDesktop],
  );

  const isActive = React.useCallback(
    (path: string) => {
      const target = path.split('?')[0];
      return location.pathname === target || location.pathname.startsWith(target + '/');
    },
    [location.pathname],
  );

  const displayName = React.useMemo(() => {
    if (!account) return '';
    const { givenName, familyName, email } = account;
    if (givenName && familyName) return `${givenName} ${familyName}`;
    return givenName || email;
  }, [account]);

  return (
    <>
      {scoutNav.profileIds.map((profileId) => (
        <ProfileJoinObserver key={profileId} profileId={profileId} onResolved={scoutNav.onJoinResolved} />
      ))}
      <AppLayoutView
        isDesktop={isDesktop}
        displayName={displayName}
        onLogout={() => {
          void logout();
        }}
        onNavigate={handleNavigation}
        isActive={isActive}
        toggleMobileDrawer={toggleMobileDrawer}
        mobileDrawerOpen={mobileDrawerOpen}
        hasSharedCampaigns={hasSharedCampaigns}
        scoutSignupsItems={scoutNav.scoutSignupsItems}
        scoutReportPath={scoutNav.scoutReportPath}
        isAdmin={Boolean(isAdmin)}
        children={children}
      />
    </>
  );
};

type CampaignJoin = GqlListScoutCampaignJoinsQuery['listCampaignsByProfile']['campaigns'][number];

interface JoinEntry {
  campaigns: readonly CampaignJoin[] | null;
  loading: boolean;
  error: boolean;
}

interface JoinedGroup {
  unitCampaignId: string;
  campaignName: string;
  campaignYear: number;
  profileIds: Set<string>;
}

interface ScoutNavigation {
  profileIds: readonly string[];
  onJoinResolved: (profileId: string, campaigns: readonly CampaignJoin[] | null, loading: boolean, error: boolean) => void;
  scoutSignupsItems: readonly ScoutSignupsNavItem[];
  scoutReportPath: string | null;
}

function incomingCampaignsOf(data: GqlListScoutCampaignJoinsQuery | undefined): readonly CampaignJoin[] | null {
  return data?.listCampaignsByProfile?.campaigns ?? null;
}

type ApolloClient = ReturnType<typeof useApolloClient>;

type JoinRestState = {
  profileId: string;
  nextToken: string | null;
  campaigns: CampaignJoin[];
  loading: boolean;
  failed: boolean;
};

// Drains listCampaignsByProfile.nextToken pages (same pattern as
// ShowSellOpportunitiesPage.useCompleteScoutCampaignJoins) so a join on
// page 2+ still yields sidebar navigation.
function drainObserverJoins(
  client: ApolloClient,
  profileId: string,
  firstCampaigns: readonly CampaignJoin[],
  nextToken: string,
  signal: AbortSignal,
): Promise<CampaignJoin[]> {
  const fetchPage = tokenConnectionFetcher<CampaignJoin>({
    client,
    query: LIST_SCOUT_CAMPAIGN_JOINS,
    rootField: 'listCampaignsByProfile',
    rowsField: 'campaigns',
    variables: { profileId },
    signal,
  });
  return loadReportDataset(fetchPage, {
    limit: 100,
    signal,
    identity: (row) => row.campaignId,
    retry: { attempts: 1 },
    resume: { cursor: nextToken, pages: 1, rows: [...firstCampaigns] },
  }).then((dataset) => dataset.rows);
}

// Stale-on-error policy: while a joins refetch/drain is loading, the
// first-page (or already-drained) campaigns stay visible, but a failed
// joins read (entry.error) is excluded from navigation by activeJoinsOf,
// so failures are never masked as active joins.
function nextTokenOf(data: GqlListScoutCampaignJoinsQuery | undefined): string | null {
  return data?.listCampaignsByProfile?.nextToken ?? null;
}

function restCampaigns(rest: JoinRestState, first: readonly CampaignJoin[] | null): readonly CampaignJoin[] | null {
  return rest.campaigns.length > 0 ? rest.campaigns : first;
}

function observerCampaigns(
  data: GqlListScoutCampaignJoinsQuery | undefined,
  rest: JoinRestState,
  profileId: string,
): { campaigns: readonly CampaignJoin[] | null; loadingRest: boolean; failedRest: boolean } {
  const firstCampaigns = incomingCampaignsOf(data);
  const nextToken = nextTokenOf(data);
  if (!nextToken) return { campaigns: firstCampaigns, loadingRest: false, failedRest: false };
  if (rest.profileId !== profileId || rest.nextToken !== nextToken) {
    return { campaigns: firstCampaigns, loadingRest: true, failedRest: false };
  }
  return { campaigns: restCampaigns(rest, firstCampaigns), loadingRest: rest.loading, failedRest: rest.failed };
}

const ProfileJoinObserver: React.FC<{
  profileId: string;
  onResolved: (profileId: string, campaigns: readonly CampaignJoin[] | null, loading: boolean, error: boolean) => void;
}> = ({ profileId, onResolved }) => {
  const client = useApolloClient();
  const { data, loading, error } = useQuery<GqlListScoutCampaignJoinsQuery>(LIST_SCOUT_CAMPAIGN_JOINS, {
    variables: { profileId, limit: 100 },
  });
  const firstCampaigns = React.useMemo(() => incomingCampaignsOf(data) ?? [], [data]);
  const nextToken = data?.listCampaignsByProfile?.nextToken ?? null;
  const [rest, setRest] = React.useState<JoinRestState>({ profileId, nextToken: null, campaigns: [], loading: false, failed: false });
  React.useEffect(() => {
    if (!nextToken) return undefined;
    const controller = new AbortController();
    let active = true;
    setRest({ profileId, nextToken, campaigns: [], loading: true, failed: false });
    void drainObserverJoins(client, profileId, firstCampaigns, nextToken, controller.signal)
      .then((campaigns) => {
        if (active) setRest({ profileId, nextToken, campaigns, loading: false, failed: false });
      })
      .catch(() => {
        if (active) setRest({ profileId, nextToken, campaigns: [], loading: false, failed: true });
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [client, firstCampaigns, nextToken, profileId]);
  const resolved = React.useMemo(
    () => observerCampaigns(data, rest, profileId),
    [data, rest, profileId],
  );
  React.useEffect(() => {
    onResolved(profileId, resolved.campaigns, loading || resolved.loadingRest, Boolean(error) || resolved.failedRest);
  }, [profileId, resolved, loading, error, onResolved]);
  return null;
};

type OwnProfileRow = GqlListMyProfilesQuery['listMyProfiles']['profiles'][number];
type SharedProfileRow = GqlListMySharesSummaryQuery['listMyShares'][number];

const EMPTY_OWN_PROFILES: readonly OwnProfileRow[] = [];
const EMPTY_SHARED_PROFILES: readonly SharedProfileRow[] = [];

function ownProfilesOf(data: GqlListMyProfilesQuery | undefined): readonly OwnProfileRow[] {
  return data?.listMyProfiles?.profiles ?? EMPTY_OWN_PROFILES;
}

function sharedProfilesOf(data: GqlListMySharesSummaryQuery | undefined): readonly SharedProfileRow[] {
  return data?.listMyShares ?? EMPTY_SHARED_PROFILES;
}

function allReportableProfileIds(
  ownProfiles: readonly OwnProfileRow[],
  shares: readonly SharedProfileRow[],
): string[] {
  return [...new Set([...ownProfiles.map((p) => p.profileId), ...shares.map((s) => s.profileId)])];
}

// Invariant: JoinedGroup.unitCampaignId is guaranteed non-empty because
// activeJoinsOf filters falsy unitCampaignId values before grouping.
function activeJoinsOf(entry: JoinEntry | undefined): readonly CampaignJoin[] {
  if (!entry || entry.error || !entry.campaigns) return [];
  return entry.campaigns.filter((campaign) => Boolean(campaign.unitCampaignId) && campaign.isActive);
}

function recordJoinedGroup(groups: Map<string, JoinedGroup>, profileId: string, campaign: CampaignJoin): void {
  const unitCampaignId = campaign.unitCampaignId!;
  const existing = groups.get(unitCampaignId);
  if (!existing) {
    groups.set(unitCampaignId, {
      unitCampaignId,
      campaignName: campaign.campaignName || 'Unit Campaign',
      campaignYear: campaign.campaignYear,
      profileIds: new Set([profileId]),
    });
    return;
  }
  existing.profileIds.add(profileId);
  if (campaign.campaignYear > existing.campaignYear) {
    existing.campaignYear = campaign.campaignYear;
    existing.campaignName = campaign.campaignName || existing.campaignName;
  }
}

function collectJoinedGroups(
  profileIds: readonly string[],
  joinsByProfile: Record<string, JoinEntry>,
): JoinedGroup[] {
  const groups = new Map<string, JoinedGroup>();
  for (const profileId of profileIds) {
    for (const campaign of activeJoinsOf(joinsByProfile[profileId])) {
      recordJoinedGroup(groups, profileId, campaign);
    }
  }
  return [...groups.values()].sort(
    (a, b) => b.campaignYear - a.campaignYear || a.unitCampaignId.localeCompare(b.unitCampaignId),
  );
}

function groupProfileArg(group: JoinedGroup): string | undefined {
  return group.profileIds.size === 1 ? [...group.profileIds][0] : undefined;
}

function toSignupsNavItem(group: JoinedGroup, single: boolean): ScoutSignupsNavItem | null {
  const path = scoutSignupsPath({ unitCampaignId: group.unitCampaignId, profileId: groupProfileArg(group) });
  if (!path) return null;
  return {
    key: group.unitCampaignId,
    label: single ? 'Show & Sell signups' : `${group.campaignName} signups`,
    path,
    testId: single ? 'nav-scout-signups' : `nav-scout-signups-${group.unitCampaignId}`,
  };
}

function toSignupsNavItems(groups: readonly JoinedGroup[]): ScoutSignupsNavItem[] {
  const single = groups.length === 1;
  return groups.flatMap((group) => {
    const item = toSignupsNavItem(group, single);
    return item ? [item] : [];
  });
}

// Agrees with activeJoinsOf: a failed joins read falls back to the
// unscoped report for this profile rather than a possibly stale scope.
function needsUnscopedReport(readable: boolean, entry: JoinEntry | undefined): boolean {
  return !readable || Boolean(entry?.error);
}

function singleProfileReportPath(
  profileId: string,
  readable: boolean,
  entry: JoinEntry | undefined,
  unitCampaignId: string | null,
): string | null {
  if (needsUnscopedReport(readable, entry)) return scoutReportPath({ profileId });
  if (!entry || entry.loading) return null;
  return scoutReportPath({ unitCampaignId, profileId });
}

function resolveScoutReportPath(
  reportProfileIds: readonly string[],
  readableProfileIds: readonly string[],
  joinsByProfile: Record<string, JoinEntry>,
  groups: readonly JoinedGroup[],
  identityComplete: boolean,
): string | null {
  if (reportProfileIds.length === 0) return null;
  if (reportProfileIds.length > 1 || !identityComplete) return scoutReportPath();
  const singleProfileId = reportProfileIds[0];
  const unitCampaignId = groups.length > 0 ? groups[0].unitCampaignId : null;
  return singleProfileReportPath(
    singleProfileId,
    readableProfileIds.includes(singleProfileId),
    joinsByProfile[singleProfileId],
    unitCampaignId,
  );
}

function isSameJoinEntry(
  existing: JoinEntry | undefined,
  campaigns: readonly CampaignJoin[] | null,
  loading: boolean,
  error: boolean,
): boolean {
  if (!existing) return false;
  return existing.campaigns === campaigns && existing.loading === loading && existing.error === error;
}

// Best-effort partial navigation is intentional: when one identity source
// fails without cached data, rows from the other source still drive
// navigation (e.g. owned signups survive a shares failure), except the
// single-profile report fast path, which isIdentityComplete gates to the
// generic picker route. Cached rows are kept on revalidation errors.
function usableIdentityRows(
  profiles: { data?: GqlListMyProfilesQuery },
  shares: { data?: GqlListMySharesSummaryQuery },
) {
  return {
    own: ownProfilesOf(profiles.data),
    shared: sharedProfilesOf(shares.data),
  };
}

function useScoutNavigation(): ScoutNavigation {
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, { variables: { limit: 100 } });
  const shares = useQuery<GqlListMySharesSummaryQuery>(LIST_MY_SHARES_SUMMARY);
  const identitySettled = isIdentitySettled(profiles, shares);
  const identityComplete = isIdentityComplete(profiles, shares);
  const { own, shared } = usableIdentityRows(profiles, shares);
  const profileIds = React.useMemo(
    () => (identitySettled ? readableProfiles(own, shared).map((p) => p.profileId) : []),
    [identitySettled, own, shared],
  );
  const reportProfileIds = React.useMemo(
    () => (identitySettled ? allReportableProfileIds(own, shared) : []),
    [identitySettled, own, shared],
  );
  const [joinsByProfile, setJoinsByProfile] = React.useState<Record<string, JoinEntry>>({});
  const onJoinResolved = React.useCallback(
    (profileId: string, campaigns: readonly CampaignJoin[] | null, loading: boolean, error: boolean) => {
      setJoinsByProfile((prev) => {
        if (isSameJoinEntry(prev[profileId], campaigns, loading, error)) return prev;
        return { ...prev, [profileId]: { campaigns, loading, error } };
      });
    },
    [],
  );
  const groups = React.useMemo(() => collectJoinedGroups(profileIds, joinsByProfile), [profileIds, joinsByProfile]);
  return {
    profileIds,
    onJoinResolved,
    scoutSignupsItems: identitySettled ? toSignupsNavItems(groups) : [],
    scoutReportPath: identitySettled
      ? resolveScoutReportPath(reportProfileIds, profileIds, joinsByProfile, groups, identityComplete)
      : null,
  };
}

const AppLayoutView: React.FC<{
  isDesktop: boolean;
  displayName: string;
  onLogout: () => void;
  onNavigate: (path: string) => void;
  isActive: (path: string) => boolean;
  toggleMobileDrawer: () => void;
  mobileDrawerOpen: boolean;
  hasSharedCampaigns: boolean;
  scoutSignupsItems: readonly ScoutSignupsNavItem[];
  scoutReportPath: string | null;
  isAdmin: boolean;
  children?: React.ReactNode;
}> = ({
  isDesktop,
  displayName,
  onLogout,
  onNavigate,
  isActive,
  toggleMobileDrawer,
  mobileDrawerOpen,
  hasSharedCampaigns,
  scoutSignupsItems,
  scoutReportPath,
  isAdmin,
  children,
}) => (
  <Box sx={{ display: 'flex' }}>
    <AppBar position="fixed" color="default" sx={{ zIndex: (theme) => theme.zIndex.drawer + 1 }}>
      <Toolbar sx={{ justifyContent: 'space-between', gap: 1, px: { xs: 1, sm: 2, md: 3 } }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flex: 1, minWidth: 0 }}>
          {!isDesktop && (
            <IconButton
              color="inherit"
              aria-label="open drawer"
              edge="start"
              onClick={toggleMobileDrawer}
              sx={{ mr: 0.5 }}
            >
              <MenuIcon />
            </IconButton>
          )}

          <Box
            component="button"
            tabIndex={0}
            sx={{
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              cursor: 'pointer',
              background: 'none',
              border: 'none',
              padding: 0,
              minWidth: 0,
              flex: 1,
            }}
            onClick={() => onNavigate('/home')}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                onNavigate('/home');
              }
            }}
          >
            <Box
              component="img"
              src="/kernelworx-logo.svg"
              alt="KernelWorx mark"
              sx={{
                width: { xs: 28, sm: 32, md: 36 },
                height: { xs: 28, sm: 32, md: 36 },
                flexShrink: 0,
              }}
            />
            <Typography
              variant="h6"
              noWrap
              component="div"
              sx={{
                fontFamily: displayFont,
                fontWeight: 700,
                fontSize: { xs: '1.25rem', sm: '1.35rem' },
                lineHeight: 1,
                letterSpacing: '-0.01em',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                minWidth: 0,
              }}
            >
              <Box component="span" sx={{ color: 'text.primary' }}>
                Kernel
              </Box>
              <Box component="span" sx={{ color: 'primary.main' }}>
                Worx
              </Box>
            </Typography>
          </Box>
        </Box>

        <Button
          color="inherit"
          aria-label="Sign out"
          onClick={onLogout}
          startIcon={<LogoutIcon sx={{ fontSize: '1.25rem', color: brand.text.secondary }} />}
          sx={{
            textTransform: 'none',
            fontWeight: 600,
            color: brand.text.primary,
            borderRadius: brand.radius.md,
            fontFamily: displayFont,
            '&:hover': {
              backgroundColor: brand.fill.tertiary,
            },
          }}
        >
          <Box component="span" sx={{ display: { xs: 'none', sm: 'inline' } }}>
            Sign out
          </Box>
        </Button>
      </Toolbar>
    </AppBar>

    {isDesktop ? (
      <Drawer
        variant="permanent"
        sx={{
          width: DRAWER_WIDTH,
          flexShrink: 0,
          '& .MuiDrawer-paper': drawerPaperSx,
        }}
      >
        <DrawerContent
          onNavigate={onNavigate}
          isActive={isActive}
          hasSharedCampaigns={hasSharedCampaigns}
          scoutSignupsItems={scoutSignupsItems}
          scoutReportPath={scoutReportPath}
          isAdmin={isAdmin}
          displayName={displayName}
          onLogout={onLogout}
        />
      </Drawer>
    ) : (
      <Drawer
        variant="temporary"
        anchor="left"
        open={mobileDrawerOpen}
        onClose={toggleMobileDrawer}
        ModalProps={{ keepMounted: true }}
        sx={{
          '& .MuiDrawer-paper': drawerPaperSx,
        }}
      >
        <DrawerContent
          onNavigate={onNavigate}
          isActive={isActive}
          hasSharedCampaigns={hasSharedCampaigns}
          scoutSignupsItems={scoutSignupsItems}
          scoutReportPath={scoutReportPath}
          isAdmin={isAdmin}
          displayName={displayName}
          onLogout={onLogout}
        />
      </Drawer>
    )}

    <Box
      component="main"
      sx={{
        flexGrow: 1,
        width: 0,
        minWidth: 0,
        bgcolor: brand.background.layout,
        minHeight: '100vh',
      }}
    >
      <Toolbar />
      <Container
        maxWidth="lg"
        sx={{
          py: { xs: 2, sm: 3, md: 4 },
          px: { xs: 1, sm: 2, md: 3 },
          minWidth: 0,
        }}
      >
        {children}
        <Outlet />
      </Container>
    </Box>

    <Toast />
  </Box>
);
