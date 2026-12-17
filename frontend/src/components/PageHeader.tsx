/**
 * PageHeader - Consistent page header for authenticated app pages
 *
 * Provides a branded header card with a primary left accent,
 * page title, optional subtitle, optional back button, optional icon,
 * and optional action slot.
 */

import React from 'react';
import { Link } from 'react-router-dom';
import { Box, Card, CardContent, Typography, Stack, IconButton, Button } from '@mui/material';
import { ArrowBack as BackIcon, type SvgIconComponent } from '@mui/icons-material';
import { brand } from '../lib/theme';

type BackButtonProps = {
  label?: string;
  'aria-label'?: string;
  disabled?: boolean;
} &
  (
    | {
        /**
         * A route to navigate to, rendered as a real link. A screen whose back
         * affordance is a destination (a report reached from the campaign it reports
         * on) hands `to` rather than `onClick`: the address stays visible, copyable,
         * and openable in a new tab, which is how a report link gets handed to the
         * person it is about.
         */
        to: string;
        onClick?: never;
      }
    | {
        to?: never;
        onClick: () => void;
      }
  );

interface HeaderBackButtonProps {
  backButton: BackButtonProps;
}

const HeaderBackButton: React.FC<HeaderBackButtonProps> = ({ backButton }) => {
  const { label, 'aria-label': ariaLabel, disabled } = backButton;
  if (backButton.to !== undefined) return <BackLinkButton to={backButton.to} label={label} ariaLabel={ariaLabel} disabled={disabled} />;
  if (label) return <BackLabelButton label={label} onClick={backButton.onClick} ariaLabel={ariaLabel} disabled={disabled} />;
  return <BackIconButton onClick={backButton.onClick} ariaLabel={ariaLabel} disabled={disabled} />;
};

interface BackVariantProps {
  label?: string;
  ariaLabel?: string;
  disabled?: boolean;
}

/**
 * A back destination: a real link, so the address is copyable and openable elsewhere.
 *
 * While disabled it is a button instead. MUI disables a link-styled button by dropping
 * its click handler, but the `<a href>` underneath still navigates on a middle-click or
 * an "open link in new tab", and a disabled affordance that still goes somewhere is not
 * disabled.
 */
const BackLinkButton: React.FC<{ to: string } & BackVariantProps> = ({ to, label, ariaLabel, disabled }) => {
  const text = label ?? 'Back';
  if (disabled === true) {
    return (
      <Button startIcon={<BackIcon />} disabled size="small" sx={{ mr: 1 }} aria-label={ariaLabel}>
        {text}
      </Button>
    );
  }
  return (
    <Button component={Link} to={to} startIcon={<BackIcon />} aria-label={ariaLabel} size="small" sx={{ mr: 1 }}>
      {text}
    </Button>
  );
};

/** A back action named in words. */
const BackLabelButton: React.FC<{ label: string; onClick: () => void } & BackVariantProps> = ({ label, onClick, ariaLabel, disabled }) => (
  <Button startIcon={<BackIcon />} onClick={onClick} aria-label={ariaLabel} disabled={disabled} size="small" sx={{ mr: 1 }}>
    {label}
  </Button>
);

/** A back action with only an icon, announced as 'Back' unless a label says otherwise. */
const BackIconButton: React.FC<{ onClick: () => void } & BackVariantProps> = ({ onClick, ariaLabel, disabled }) => (
  <IconButton onClick={onClick} edge="start" aria-label={ariaLabel ?? 'Back'} disabled={disabled} size="small" sx={{ mr: 1 }}>
    <BackIcon />
  </IconButton>
);

interface HeaderTitleProps {
  title: string;
  subtitle?: string;
  backButton?: BackButtonProps;
  icon?: SvgIconComponent;
}

const HeaderTitle: React.FC<HeaderTitleProps> = ({ title, subtitle, backButton, icon: Icon }) => (
  <Box sx={{ minWidth: 0, flex: 1 }}>
    <Stack direction="row" alignItems="center" spacing={1} sx={{ minWidth: 0 }}>
      {backButton && <HeaderBackButton backButton={backButton} />}
      {Icon && <Icon sx={{ color: 'text.secondary', verticalAlign: 'bottom', mr: 0.5, flexShrink: 0 }} />}
      <Typography variant="h4" component="h1" sx={{ mb: subtitle ? 0.5 : 0, wordBreak: 'break-word', minWidth: 0 }}>
        {title}
      </Typography>
    </Stack>
    {subtitle && (
      <Typography variant="body1" sx={{ color: 'text.secondary', mt: 0.5, wordBreak: 'break-word' }}>
        {subtitle}
      </Typography>
    )}
  </Box>
);

interface PageHeaderProps {
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
  backButton?: BackButtonProps;
  icon?: SvgIconComponent;
  children?: React.ReactNode;
}

export const PageHeader: React.FC<PageHeaderProps> = ({ title, subtitle, action, backButton, icon, children }) => (
  <Card
    sx={{
      mb: { xs: 3, sm: 4 },
      borderLeft: `4px solid ${brand.primary[6]}`,
      borderRadius: brand.radius.lg,
      boxShadow: 1,
    }}
  >
    <CardContent sx={{ p: { xs: 2, sm: 3 }, '&:last-child': { pb: { xs: 2, sm: 3 } } }}>
      <Stack
        direction={{ xs: 'column', sm: 'row' }}
        justifyContent="space-between"
        alignItems={{ xs: 'flex-start', sm: 'center' }}
        spacing={2}
        sx={{ minWidth: 0, flexWrap: 'wrap' }}
      >
        <HeaderTitle title={title} subtitle={subtitle} backButton={backButton} icon={icon} />
        {action && <Box sx={{ minWidth: 0 }}>{action}</Box>}
      </Stack>
      {children}
    </CardContent>
  </Card>
);
