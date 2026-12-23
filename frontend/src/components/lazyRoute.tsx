import React, { Suspense, lazy } from 'react';
import { Box, CircularProgress } from '@mui/material';
import { RouteErrorBoundary } from './RouteErrorBoundary';

export function lazyRoute(factory: () => Promise<{ default: React.ComponentType }>): React.FC {
  const LazyComponent = lazy(factory);
  return function LazyRouteWrapper() {
    return (
      <RouteErrorBoundary>
        <Suspense
          fallback={
            <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', minHeight: '50vh' }}>
              <CircularProgress />
            </Box>
          }
        >
          <LazyComponent />
        </Suspense>
      </RouteErrorBoundary>
    );
  };
}
