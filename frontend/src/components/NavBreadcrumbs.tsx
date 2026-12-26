import React from 'react';
import { Breadcrumbs as MuiBreadcrumbs, Link, Typography, Stack } from '@mui/material';
import type { SxProps, Theme } from '@mui/material';

export interface BreadcrumbItem {
  label: string;
  onClick?: () => void;
  icon?: React.ReactNode;
}

export interface NavBreadcrumbsProps {
  items: BreadcrumbItem[];
  sx?: SxProps<Theme>;
  variant?: 'body1' | 'body2';
}

export const NavBreadcrumbs: React.FC<NavBreadcrumbsProps> = ({ items, sx, variant = 'body1' }) => {
  return (
    <MuiBreadcrumbs sx={{ mb: 2, ...sx }}>
      {items.map((item, index) => {
        const isLast = index === items.length - 1;
        const isClickable = item.onClick !== undefined;
        const content = item.icon ? (
          <Stack direction="row" alignItems="center" gap={0.5} component="span">
            {item.icon}
            {item.label}
          </Stack>
        ) : (
          item.label
        );

        const key = `${index}-${item.label}`;

        if (isLast || !isClickable) {
          return (
            <Typography key={key} variant={variant} color={isLast ? 'text.primary' : 'text.secondary'}>
              {content}
            </Typography>
          );
        }

        return (
          <Link
            key={key}
            component="button"
            variant={variant}
            onClick={item.onClick}
            sx={{ textDecoration: 'none', cursor: 'pointer' }}
          >
            {content}
          </Link>
        );
      })}
    </MuiBreadcrumbs>
  );
};

export default NavBreadcrumbs;
