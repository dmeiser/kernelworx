import React, { useState, useRef, useEffect } from 'react';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import { useMutation } from '@apollo/client/react';
import {
  Box,
  Typography,
  TextField,
  Button,
  Alert,
  CircularProgress,
  Card,
  CardContent,
  Link,
  Stack,
} from '@mui/material';
import { Check as CheckIcon } from '@mui/icons-material';
import { REDEEM_PROFILE_INVITE } from '../lib/graphql';
import { SHOW_SELL_BASE } from '../lib/units';

// Unit Admin invites are 16 chars from 2-9A-HJ-NP-Z (no 0/1/I/O); profile invites are 16-char uppercase hex (0-9A-F).
// Codes containing G-Z (excluding I/O) can only be Unit Admin invites.
const UNIT_ADMIN_ONLY_INVITE_RE = /^(?=[2-9A-HJ-NP-Z]{16}$).*[GHJ-NP-Z]/;

const isUnitAdminOnlyInviteCode = (code: string): boolean => {
  return UNIT_ADMIN_ONLY_INVITE_RE.test(code.trim().toUpperCase());
};

const buildSuccessMessage = (permissions: string[]): string => {
  return `Successfully accepted! You now have ${permissions.join(' and ')} access.`;
};

const getRedeemErrorMessage = (err: Error): string => {
  return err.message || 'Failed to accept invite. Please check the code and try again.';
};

const isCodeEmpty = (code: string): boolean => {
  return !code.trim();
};

const isInputDisabled = (loading: boolean, hasSuccess: boolean): boolean => {
  return loading || hasSuccess;
};

const isSubmitDisabled = (loading: boolean, inviteCode: string, hasSuccess: boolean): boolean => {
  return loading || isCodeEmpty(inviteCode) || hasSuccess;
};

const getSubmitButtonText = (loading: boolean): string => {
  return loading ? 'Accepting...' : 'Accept Invite';
};

export const AcceptInvitePage: React.FC = () => {
  const navigate = useNavigate();
  const [inviteCode, setInviteCode] = useState('');
  const [successMessage, setSuccessMessage] = useState('');
  const [error, setError] = useState('');
  const redirectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (redirectTimeoutRef.current) {
        clearTimeout(redirectTimeoutRef.current);
      }
    };
  }, []);

  const handleSuccess = (data: { redeemProfileInvite: { permissions: string[] } }) => {
    const share = data.redeemProfileInvite;
    setSuccessMessage(buildSuccessMessage(share.permissions));
    setInviteCode('');
    if (redirectTimeoutRef.current) {
      clearTimeout(redirectTimeoutRef.current);
    }
    redirectTimeoutRef.current = setTimeout(() => {
      void navigate('/scouts');
    }, 2000);
  };

  const handleError = (err: Error) => {
    setError(getRedeemErrorMessage(err));
  };

  const [redeemInvite, { loading }] = useMutation<{
    redeemProfileInvite: { permissions: string[] };
  }>(REDEEM_PROFILE_INVITE, {
    refetchQueries: ['ListMySharesSummary'],
    onCompleted: handleSuccess,
    onError: handleError,
  });

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccessMessage('');

    if (isCodeEmpty(inviteCode)) {
      setError('Please enter an invite code');
      return;
    }

    try {
      await redeemInvite({
        variables: {
          input: {
            inviteCode: inviteCode.trim(),
          },
        },
      });
    } catch {
      // Handled by onError callback.
    }
  };

  const hasSuccess = successMessage.length > 0;
  const inputDisabled = isInputDisabled(loading, hasSuccess);
  const submitDisabled = isSubmitDisabled(loading, inviteCode, hasSuccess);
  const buttonText = getSubmitButtonText(loading);
  const buttonIcon = loading ? <CircularProgress size={20} /> : undefined;
  const showUnitAdminHint = isUnitAdminOnlyInviteCode(inviteCode);

  return (
    <Box sx={{ maxWidth: 500, mx: 'auto', py: 4 }}>
      <Card elevation={2}>
        <CardContent>
          <Stack spacing={3}>
            <Box>
              <Box
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 0.5,
                  mb: 2,
                  flexWrap: 'wrap',
                }}
              >
                <Box component="img" src="/kernelworx-logo.svg" alt="KernelWorx mark" sx={{ width: 32, height: 32 }} />
                <Typography
                  variant="h5"
                  sx={{
                    fontFamily: '"Bricolage Grotesque", "Atkinson Hyperlegible", sans-serif',
                    fontWeight: 700,
                    lineHeight: 1,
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
              <Typography
                variant="h4"
                component="h1"
                gutterBottom
                sx={{
                  fontFamily: '"Bricolage Grotesque", "Atkinson Hyperlegible", sans-serif',
                  fontWeight: 700,
                }}
              >
                Accept Scout Profile Invite
              </Typography>
              <Typography variant="body2" color="text.secondary">
                Enter the invite code you received to gain access to a Scout Profile
              </Typography>
            </Box>

            {successMessage && (
              <Alert
                severity="success"
                icon={<CheckIcon />}
                sx={{
                  '& .MuiAlert-message': {
                    width: '100%',
                  },
                }}
              >
                {successMessage}
              </Alert>
            )}

            {error && <Alert severity="error">{error}</Alert>}

            {showUnitAdminHint && (
              <Alert severity="info" data-testid="unit-admin-invite-hint">
                This looks like a Unit Admin invite code. Redeem it on the{' '}
                <Link component={RouterLink} to={`${SHOW_SELL_BASE}/units`}>
                  Units page
                </Link>
                .
              </Alert>
            )}

            <form
              onSubmit={(e) => {
                void handleSubmit(e);
              }}
            >
              <Stack spacing={2}>
                <TextField
                  fullWidth
                  label="Invite Code"
                  placeholder="Enter the code from your invite"
                  value={inviteCode}
                  onChange={(e) => setInviteCode(e.target.value.toUpperCase())}
                  disabled={inputDisabled}
                  autoFocus
                  variant="outlined"
                />

                <Button
                  fullWidth
                  variant="contained"
                  size="large"
                  type="submit"
                  disabled={submitDisabled}
                  startIcon={buttonIcon}
                >
                  {buttonText}
                </Button>
              </Stack>
            </form>

            <Box
              sx={{
                p: 2,
                bgcolor: 'action.hover',
                borderRadius: 1,
              }}
            >
              <Stack spacing={1}>
                <Typography variant="caption" color="text.secondary">
                  <strong>Have a Unit Admin invite code?</strong> Redeem it on the{' '}
                  <Link
                    component={RouterLink}
                    to={`${SHOW_SELL_BASE}/units`}
                    data-testid="unit-admin-invite-link"
                  >
                    Units page
                  </Link>
                  .
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  <strong>Don't have an invite code?</strong> Ask the profile owner to send you one, or ask them to share
                  the profile directly with your email address.
                </Typography>
              </Stack>
            </Box>
          </Stack>
        </CardContent>
      </Card>
    </Box>
  );
};
