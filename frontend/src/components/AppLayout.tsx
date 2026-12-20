import React from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { useQuery } from '@apollo/client/react';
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
import { joinableProfiles, scoutReportPath, scoutSignupsPath, SHOW_SELL_BASE } from '../lib/units';
import { Toast } from './Toast';
import { Outlet } from 'react-router-dom';
import { LIST_MY_PROFILES, LIST_MY_SHARED_CAMPAIGNS, LIST_MY_SHARES, LIST_SCOUT_CAMPAIGN_JOINS } from '../lib/graphql';
import { brand, displayFont } from '../lib/theme';
import type {
  GqlListMyProfilesQuery,
  GqlListMySharesQuery,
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

const DrawerContent: React.FC<{
  onNavigate: (path: string) => void;
  isActive: (path: string) => boolean;
  hasSharedCampaigns: boolean;
  scoutSignupsPath: string | null;
  scoutReportPath: string | null;
  isAdmin: boolean;
  displayName: string;
  onLogout: () => void;
}> = ({ onNavigate, isActive, hasSharedCampaigns, scoutSignupsPath, scoutReportPath, isAdmin, displayName, onLogout }) => (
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
      {scoutSignupsPath && (
        <ListItemButton
          onClick={() => onNavigate(scoutSignupsPath)}
          selected={isActive(scoutSignupsPath)}
          sx={navItemSx}
          data-testid="nav-scout-signups"
        >
          <ListItemIcon>
            <EventAvailableIcon />
          </ListItemIcon>
          <ListItemText primary="Show & Sell signups" />
        </ListItemButton>
      )}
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
  const { scoutSignupsPath, scoutReportPath } = useScoutNavigation();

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
    (path: string) => location.pathname === path || location.pathname.startsWith(path + '/'),
    [location.pathname],
  );

  const displayName = React.useMemo(() => {
    if (!account) return '';
    const { givenName, familyName, email } = account;
    if (givenName && familyName) return `${givenName} ${familyName}`;
    return givenName || email;
  }, [account]);

  return (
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
      scoutSignupsPath={scoutSignupsPath}
      scoutReportPath={scoutReportPath}
      isAdmin={Boolean(isAdmin)}
      children={children}
    />
  );
};

interface ScoutNavigation {
  scoutSignupsPath: string | null;
  scoutReportPath: string | null;
}

function ownProfilesOf(data: GqlListMyProfilesQuery | undefined) {
  return data?.listMyProfiles?.profiles ?? [];
}

function sharedProfilesOf(data: GqlListMySharesQuery | undefined) {
  return data?.listMyShares ?? [];
}

function pickJoinedUnitCampaignId(data: GqlListScoutCampaignJoinsQuery | undefined): string | null {
  const campaigns = data?.listCampaignsByProfile?.campaigns;
  if (!campaigns) return null;
  return selectUnitCampaignId(campaigns);
}

function selectUnitCampaignId(
  campaigns: readonly { unitCampaignId?: string | null; isActive: boolean; campaignYear: number }[],
): string | null {
  const active = campaigns.filter((campaign) => Boolean(campaign.unitCampaignId) && campaign.isActive);
  const selected = [...active].sort((a, b) => b.campaignYear - a.campaignYear)[0];
  return selected ? selected.unitCampaignId! : null;
}

function buildScoutNavigation(
  profileCount: number,
  singleProfileId: string,
  unitCampaignId: string | null,
): ScoutNavigation {
  if (profileCount === 0) return { scoutSignupsPath: null, scoutReportPath: null };
  if (profileCount > 1) return { scoutSignupsPath: null, scoutReportPath: scoutReportPath() };
  return {
    scoutSignupsPath: unitCampaignId ? scoutSignupsPath(unitCampaignId, singleProfileId) : null,
    scoutReportPath: scoutReportPath(singleProfileId, unitCampaignId),
  };
}

function isPendingOrFailed(query: { loading: boolean; error?: unknown }): boolean {
  return query.loading || Boolean(query.error);
}

function hasIdentityResult(
  profiles: { loading: boolean; error?: unknown; data?: GqlListMyProfilesQuery },
  shares: { loading: boolean; error?: unknown; data?: GqlListMySharesQuery },
): boolean {
  if (isPendingOrFailed(profiles) || isPendingOrFailed(shares)) return false;
  return Boolean(profiles.data?.listMyProfiles);
}

function useScoutNavigation(): ScoutNavigation {
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, {
    variables: { limit: 100 },
    fetchPolicy: 'cache-first',
  });
  const shares = useQuery<GqlListMySharesQuery>(LIST_MY_SHARES, { fetchPolicy: 'cache-first' });
  const ready = hasIdentityResult(profiles, shares);
  const candidates = ready ? joinableProfiles(ownProfilesOf(profiles.data), sharedProfilesOf(shares.data)) : [];
  const singleProfileId = candidates.length === 1 ? candidates[0].profileId : '';
  const { data: joinsData } = useQuery<GqlListScoutCampaignJoinsQuery>(LIST_SCOUT_CAMPAIGN_JOINS, {
    variables: { profileId: singleProfileId },
    skip: singleProfileId === '',
    fetchPolicy: 'cache-first',
  });
  if (!ready) return { scoutSignupsPath: null, scoutReportPath: null };
  return buildScoutNavigation(candidates.length, singleProfileId, pickJoinedUnitCampaignId(joinsData));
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
  scoutSignupsPath: string | null;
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
  scoutSignupsPath,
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
          scoutSignupsPath={scoutSignupsPath}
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
          scoutSignupsPath={scoutSignupsPath}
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
