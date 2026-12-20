import React, { useState, useEffect } from 'react';
import { Alert } from '@mui/material';
import { fetchAuthSession } from 'aws-amplify/auth';
import { resolveActiveKeyFromSession, markSessionDismissed } from '../lib/amrTripwire';

export const AmrTripwireBanner: React.FC = () => {
  const [visible, setVisible] = useState(false);
  const [dismissKey, setDismissKey] = useState<string>('amr_tripwire_dismissed');

  useEffect(() => {
    let mounted = true;

    const checkToken = async () => {
      try {
        const session = await fetchAuthSession();
        const activeKey = resolveActiveKeyFromSession(session);

        if (!mounted || !activeKey) {
          return;
        }

        setDismissKey(activeKey);
        setVisible(true);
      } catch {
        // intentionally ignored
      }
    };

    void checkToken();

    return () => {
      mounted = false;
    };
  }, []);

  const handleDismiss = () => {
    markSessionDismissed(dismissKey);
    setVisible(false);
  };

  if (!visible) {
    return null;
  }

  return (
    <Alert severity="error" variant="filled" onClose={handleDismiss} sx={{ mb: 3 }} data-testid="amr-tripwire-banner">
      Cognito token behavior changed: a native amr claim appeared in your token. Report this to operations — the MFA
      claim injection may be retireable.
    </Alert>
  );
};
