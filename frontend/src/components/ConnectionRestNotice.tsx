import React from 'react';
import { Box, Typography } from '@mui/material';
import { ErrorNote } from './ErrorAlert';

export const ConnectionRestNotice: React.FC<{ loading: boolean; failed: boolean }> = ({ loading, failed }) => {
  if (loading) {
    return (
      <Box data-testid="connection-rest-loading" sx={{ pt: 1 }}>
        <Typography color="text.secondary">Loading the rest of this list…</Typography>
      </Box>
    );
  }
  return (
    <ErrorNote message={failed ? 'The rest of this list could not be loaded, so some rows are not shown.' : null} />
  );
};
