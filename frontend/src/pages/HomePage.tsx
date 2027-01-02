/**
 * HomePage - Private landing page for authenticated users
 *
 * Features:
 * - Welcome message with user's display name
 * - News & Updates section (placeholder for future announcements)
 * - Quick-action tiles to common destinations
 */

import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Box, Typography, Grid, Card, CardActionArea, CardContent, Stack } from '@mui/material';
import PersonIcon from '@mui/icons-material/Person';
import PaymentIcon from '@mui/icons-material/Payment';
import InventoryIcon from '@mui/icons-material/Inventory';
import GroupIcon from '@mui/icons-material/Group';
import EventIcon from '@mui/icons-material/Event';
import { PageHeader } from '../components/PageHeader';
import { useAuth } from '../contexts/AuthContext';
import { useShowAndSellAccess } from '../hooks/useShowAndSellAccess';

interface QuickActionTileProps {
  title: string;
  description: string;
  icon: React.ReactNode;
  onClick: () => void;
}

const QuickActionTile: React.FC<QuickActionTileProps> = ({ title, description, icon, onClick }) => (
  <Card
    sx={{
      transition: (theme) =>
        `transform ${theme.transitions.duration.short}ms ${theme.transitions.easing.easeInOut}, box-shadow ${theme.transitions.duration.short}ms ${theme.transitions.easing.easeInOut}`,
      '&:hover': {
        transform: 'translateY(-2px)',
        boxShadow: (theme) => theme.shadows[4],
      },
    }}
  >
    <CardActionArea onClick={onClick} sx={{ height: '100%', p: 1 }}>
      <CardContent sx={{ p: 2 }}>
        <Stack spacing={1.5} alignItems="flex-start">
          <Box sx={{ color: 'primary.main' }}>{icon}</Box>
          <Typography variant="h6" component="h2" sx={{ color: 'text.primary' }}>
            {title}
          </Typography>
          <Typography variant="body2" sx={{ color: 'text.secondary' }}>
            {description}
          </Typography>
        </Stack>
      </CardContent>
    </CardActionArea>
  </Card>
);

export const HomePage: React.FC = () => {
  const navigate = useNavigate();
  const { account } = useAuth();
  // Same eligibility gate as the sidebar: the Show & Sells tile only renders
  // for unit admins and joined scout campaign members (skipped without an
  // account, hidden on a failed access query).
  const showShowAndSells = useShowAndSellAccess(Boolean(account));

  const displayName = React.useMemo(() => {
    if (!account) return '';
    const { givenName, familyName, email } = account;
    if (givenName && familyName) return `${givenName} ${familyName}`;
    return givenName || email;
  }, [account]);

  return (
    <Box>
      <PageHeader
        title={`Welcome back${displayName ? `, ${displayName.split(' ')[0]}` : ''}`}
        subtitle="Here's what's happening with your popcorn sale."
      />

      {/* News & Updates */}
      <Card sx={{ p: { xs: 2, sm: 3 }, mb: { xs: 3, sm: 4 }, borderRadius: 2 }}>
        <Typography variant="h5" component="h2" gutterBottom>
          News & Updates
        </Typography>
        <Typography variant="body1" sx={{ color: 'text.secondary' }}>
          Welcome to KernelWorx. Watch this space for announcements, new features, and tips for managing your popcorn
          sales.
        </Typography>
      </Card>

      {/* Quick Actions */}
      <Typography variant="h5" component="h2" gutterBottom>
        Quick Actions
      </Typography>
      <Grid container spacing={3}>
        <Grid size={{ xs: 12, sm: 6, md: 4 }}>
          <QuickActionTile
            title="My Scouts"
            description="View and manage your seller profiles."
            icon={<PersonIcon fontSize="large" />}
            onClick={() => {
              void navigate('/scouts');
            }}
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 4 }}>
          <QuickActionTile
            title="Payment Methods"
            description="Set up how buyers can pay you."
            icon={<PaymentIcon fontSize="large" />}
            onClick={() => {
              void navigate('/payment-methods');
            }}
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 4 }}>
          <QuickActionTile
            title="Catalogs"
            description="Browse available product catalogs."
            icon={<InventoryIcon fontSize="large" />}
            onClick={() => {
              void navigate('/catalogs');
            }}
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 4 }}>
          <QuickActionTile
            title="Units"
            description="View and manage your units."
            icon={<GroupIcon fontSize="large" />}
            onClick={() => {
              void navigate('/units');
            }}
          />
        </Grid>
        {showShowAndSells && (
          <Grid size={{ xs: 12, sm: 6, md: 4 }}>
            <QuickActionTile
              title="Show & Sells"
              description="Browse events and sign your scouts up for shifts."
              icon={<EventIcon fontSize="large" />}
              onClick={() => {
                void navigate('/show-sells');
              }}
            />
          </Grid>
        )}
      </Grid>
    </Box>
  );
};
