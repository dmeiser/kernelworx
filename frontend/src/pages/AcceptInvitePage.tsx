/**
 * AcceptInvitePage - Accept a Scout share invite, a unit admin invite, or a
 * unit campaign invite
 *
 * One page, three invite kinds, switched with a toggle group (or pre-selected
 * with the clean path segment `/accept-invite/:mode`; documented mode values
 * are `profile`, `unit`, and `unit-campaign`):
 *
 * - Scout Share Invite (default, `/accept-invite` or `/accept-invite/profile`):
 *   redeems a profile invite
 *   code (`REDEEM_PROFILE_INVITE`) and lands the caller on /scouts, preserving
 *   the original behavior exactly.
 * - Unit Admin Invite (`/accept-invite/unit`): redeems a 16-character unit
 *   invite code (`REDEEM_UNIT_INVITE`) with an idempotency key, then redirects
 *   to the unit's page after the success message.
 * - Unit Campaign Invite (`/accept-invite/unit-campaign`): joins a unit
 *   campaign with its join code by rendering the shared join workflow
 *   (`UnitCampaignJoinFlow` — the same component `/join` uses, so there is
 *   exactly one join implementation). The workflow looks the campaign up, lets
 *   the caller pick an accessible Scout profile, and joins idempotently — the
 *   server provisions or selects the profile's seller campaign, so no
 *   campaign setup is ever shown.
 *
 * An optional code rides the path as `/accept-invite/:mode/:code` (zero query
 * strings), pre-filling the invite/join code field for every mode, so
 * invite-style links (including a scanned join QR) land straight on the form.
 * Legacy `?mode=...`/`?code=...` links are silently redirected into the
 * canonical path. Toggling the invite kind navigates to `/accept-invite/:mode`
 * (replace), carrying any typed code as `/accept-invite/:mode/:code`, so a hard
 * refresh preserves both the selected mode and the entered code.
 */

import React, { useState, useRef, useEffect } from 'react';
import { Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom';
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
  Stack,
  ToggleButtonGroup,
  ToggleButton,
} from '@mui/material';
import { Check as CheckIcon } from '@mui/icons-material';
import { REDEEM_PROFILE_INVITE } from '../lib/graphql';
import { REDEEM_UNIT_INVITE } from '../lib/unitGraphql';
import { createIdempotencyKey } from '../lib/idempotency';
import { grantShowAndSellAccessInCache } from '../hooks/useShowAndSellAccess';
import { UnitCampaignJoinFlow } from '../components/units/UnitCampaignJoinFlow';
import type { GqlRedeemUnitInviteMutation } from '../types/graphql-generated';

type InviteMode = 'profile' | 'unit' | 'unit-campaign';

interface InviteCopy {
  title: string;
  subtitle: string;
}

const PROFILE_COPY: InviteCopy = {
  title: 'Accept Scout Profile Invite',
  subtitle: 'Enter the invite code you received to gain access to a Scout Profile',
};

const UNIT_COPY: InviteCopy = {
  title: 'Accept Unit Admin Invite',
  subtitle: 'Enter the 16-character invite code your unit administrator shared',
};

const UNIT_CAMPAIGN_COPY: InviteCopy = {
  title: 'Accept Unit Campaign Invite',
  subtitle: 'Enter the join code your unit administrator shared for the campaign, or scan its join QR code',
};

// ---------------------------------------------------------------------------
// Helpers (exported for unit tests)
// ---------------------------------------------------------------------------

/** Normalizes a URL invite code parameter for display and submission. */
const normalizeCodeParam = (raw: string | null | undefined): string => (raw ?? '').trim().toUpperCase();

/** Resolves a URL `mode` parameter onto one of the three invite modes;
 * `profile`, `unit`, and `unit-campaign` are the documented mode values. */
const resolveInviteMode = (modeParam: string | null | undefined): InviteMode => {
  if (modeParam === 'unit') {
    return 'unit';
  }
  if (modeParam === 'unit-campaign') {
    return 'unit-campaign';
  }
  return 'profile';
};

/** The clean path for an invite selection: `/accept-invite` (the default
 * profile mode with no code), `/accept-invite/:mode`, or
 * `/accept-invite/:mode/:code`. Any code rides the explicit `:mode` segment —
 * even the default one — so a code segment is never mistaken for a mode. */
const buildAcceptInvitePath = (mode: InviteMode, code: string): string => {
  const modeSegment = mode === 'profile' && code === '' ? '' : `/${mode}`;
  const codeSegment = code === '' ? '' : `/${encodeURIComponent(code)}`;
  return `/accept-invite${modeSegment}${codeSegment}`;
};

/** Reads one legacy query value into a trimmed string ('' when absent). */
const legacyQueryValue = (searchParams: URLSearchParams, key: string): string =>
  (searchParams.get(key) ?? '').trim();

/** The canonical clean path for a legacy ?mode=.../?code=... link: path
 * values win; anything missing from the path is carried over from the query
 * (normalized, so the redirected URL is itself canonical). Returns null when
 * the URL carries no legacy query values. */
const legacyRedirectTarget = (
  searchParams: URLSearchParams,
  modeParam: string | undefined,
  codeParam: string | undefined,
): string | null => {
  const legacyMode = legacyQueryValue(searchParams, 'mode');
  const legacyCode = legacyQueryValue(searchParams, 'code');
  // Both empty: nothing to redirect. (Concatenation keeps this branch-free
  // beyond the `if` — the component carries the complexity budget.)
  if (legacyMode + legacyCode === '') {
    return null;
  }
  return buildAcceptInvitePath(
    resolveInviteMode(modeParam ?? legacyMode),
    normalizeCodeParam(codeParam ?? legacyCode),
  );
};

/** Mode-specific header copy. */
const getInviteCopy = (mode: InviteMode): InviteCopy => {
  if (mode === 'unit') {
    return UNIT_COPY;
  }
  if (mode === 'unit-campaign') {
    return UNIT_CAMPAIGN_COPY;
  }
  return PROFILE_COPY;
};

/** Mode-specific "don't have a code?" guidance. */
const getInviteHelpText = (mode: InviteMode): string => {
  if (mode === 'unit') {
    return 'Ask a Unit Admin of the scout unit to send you one.';
  }
  if (mode === 'unit-campaign') {
    return "Ask a Unit Admin for the campaign's join code, or scan the campaign's join QR code.";
  }
  return 'Ask the profile owner to send you one, or ask them to share the profile directly with your email address.';
};

/** Whichever mutation the current mode drives owns the spinner state; the
 * unit-campaign mode runs its own workflow and has no page-level spinner. */
const isModeLoading = (mode: InviteMode, profileLoading: boolean, unitLoading: boolean): boolean => {
  if (mode === 'unit') {
    return unitLoading;
  }
  if (mode === 'unit-campaign') {
    return false;
  }
  return profileLoading;
};

// Success message builder (profile share invite)
const buildSuccessMessage = (permissions: string[]): string => {
  return `Successfully accepted! You now have ${permissions.join(' and ')} access.`;
};

// Success message builder (unit admin invite)
const buildUnitSuccessMessage = (): string => {
  return 'Successfully accepted! You are now a Unit Admin.';
};

// Where the unit flow lands after accepting
const buildUnitRedirectPath = (unitId: string): string => `/units/${unitId}`;

// Error message extractor
const getRedeemErrorMessage = (err: Error): string => {
  return err.message || 'Failed to accept invite. Please check the code and try again.';
};

// Form validation helper
const isCodeEmpty = (code: string): boolean => {
  return !code.trim();
};

// Submit button state helpers
const isInputDisabled = (loading: boolean, hasSuccess: boolean): boolean => {
  return loading || hasSuccess;
};

const isSubmitDisabled = (loading: boolean, inviteCode: string, hasSuccess: boolean): boolean => {
  return loading || isCodeEmpty(inviteCode) || hasSuccess;
};

const getSubmitButtonText = (loading: boolean): string => {
  return loading ? 'Accepting...' : 'Accept Invite';
};

const getSubmitIcon = (loading: boolean) => (loading ? <CircularProgress size={20} /> : undefined);

export const AcceptInvitePage: React.FC = () => {
  const navigate = useNavigate();
  const { mode: modeParam, code: codeParam } = useParams<{ mode?: string; code?: string }>();
  const [searchParams] = useSearchParams();

  const urlMode = resolveInviteMode(modeParam);
  const urlCode = normalizeCodeParam(codeParam);
  const urlStateKey = `${urlMode}:${urlCode}`;

  const [inviteCode, setInviteCode] = useState(urlCode);
  const [mode, setMode] = useState<InviteMode>(urlMode);
  const [successMessage, setSuccessMessage] = useState('');
  const [error, setError] = useState('');
  const redirectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const unitIdempotencyKeyRef = useRef<string | null>(null);
  const lastUrlStateRef = useRef(urlStateKey);

  const rotateUnitIdempotencyKey = () => {
    unitIdempotencyKeyRef.current = null;
  };

  const getUnitIdempotencyKey = (): string => {
    unitIdempotencyKeyRef.current ??= createIdempotencyKey();
    return unitIdempotencyKeyRef.current;
  };

  useEffect(() => {
    if (urlStateKey === lastUrlStateRef.current) {
      return;
    }
    lastUrlStateRef.current = urlStateKey;
    setMode(urlMode);
    setInviteCode(urlCode);
    setError('');
    setSuccessMessage('');
    rotateUnitIdempotencyKey();
  }, [urlStateKey, urlMode, urlCode]);

  useEffect(() => {
    return () => {
      if (redirectTimeoutRef.current) {
        clearTimeout(redirectTimeoutRef.current);
      }
    };
  }, []);

  const scheduleRedirect = (path: string) => {
    if (redirectTimeoutRef.current) {
      clearTimeout(redirectTimeoutRef.current);
    }
    redirectTimeoutRef.current = setTimeout(() => {
      void navigate(path);
    }, 2000);
  };

  const handleProfileSuccess = (data: { redeemProfileInvite: { permissions: string[] } }) => {
    const share = data.redeemProfileInvite;
    setSuccessMessage(buildSuccessMessage(share.permissions));
    setInviteCode('');
    scheduleRedirect('/scouts');
  };

  const handleUnitSuccess = (data: GqlRedeemUnitInviteMutation) => {
    setSuccessMessage(buildUnitSuccessMessage());
    setInviteCode('');
    rotateUnitIdempotencyKey();
    scheduleRedirect(buildUnitRedirectPath(data.redeemUnitInvite.unitId));
  };

  const handleError = (err: Error) => {
    setError(getRedeemErrorMessage(err));
  };

  const handleModeChange = (newValue: string | null) => {
    if (newValue === null) {
      return;
    }
    // The selected mode lives in the path (/accept-invite/:mode), so a hard
    // refresh — or a shared link — preserves it. A non-empty typed code rides
    // along as /accept-invite/:mode/:code, so toggling invite kinds keeps the
    // caller's code instead of silently dropping it. The sync effect above
    // picks the new mode and code up from the params.
    void navigate(buildAcceptInvitePath(resolveInviteMode(newValue), inviteCode.trim()), { replace: true });
  };

  const [redeemInvite, { loading: profileLoading }] = useMutation<{
    redeemProfileInvite: { permissions: string[] };
  }>(REDEEM_PROFILE_INVITE, {
    // Redeeming a Scout Share Invite for a profile that holds an active
    // unit-campaign membership flips `hasJoinedScoutCampaign` from false to
    // true: refresh the sidebar's access gate immediately. The operation-name
    // form only refetches `MyShowAndSellAccess` while that query is actively
    // watched (the mounted AppLayout sidebar), so tests that never mount
    // AppLayout see a no-op.
    refetchQueries: ['MyShowAndSellAccess'],
    onCompleted: handleProfileSuccess,
    onError: handleError,
  });

  const [redeemUnitInvite, { loading: unitLoading }] = useMutation<GqlRedeemUnitInviteMutation>(REDEEM_UNIT_INVITE, {
    // Redeeming a unit invite grants UNIT_ADMIN access: stamp the sidebar's
    // access gate directly in the cache instead of refetching
    // `MyShowAndSellAccess`. A refetch races the DynamoDB GSI behind the query
    // and can briefly re-read the pre-grant row, overwriting the fresh `true`
    // with a stale `false`; the stamp is immune to that lag.
    update: (cache, result) => {
      if (result.data?.redeemUnitInvite) {
        grantShowAndSellAccessInCache(cache, { isUnitAdmin: true });
      }
    },
    onCompleted: handleUnitSuccess,
    onError: handleError,
  });

  // Legacy ?mode=.../?code=... links keep working: redirect once, silently,
  // into the canonical clean path (replace, so Back does not bounce between
  // the two spellings). This sits AFTER every hook (an early return above
  // them would change the hook count between renders).
  const legacyTarget = legacyRedirectTarget(searchParams, modeParam, codeParam);
  if (legacyTarget !== null) {
    return <Navigate to={legacyTarget} replace />;
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setSuccessMessage('');

    if (isCodeEmpty(inviteCode)) {
      setError('Please enter an invite code');
      return;
    }

    const code = inviteCode.trim().toUpperCase();
    try {
      if (mode === 'unit') {
        await redeemUnitInvite({
          variables: {
            input: {
              inviteCode: code,
              idempotencyKey: getUnitIdempotencyKey(),
            },
          },
        });
        return;
      }
      await redeemInvite({
        variables: {
          input: {
            inviteCode: code,
          },
        },
      });
    } catch {
      // The onError callback already surfaced the message; this catch only
      // keeps the rejected mutate promise from escaping the submit handler.
    }
  };

  const hasSuccess = successMessage.length > 0;
  const loading = isModeLoading(mode, profileLoading, unitLoading);
  const inputDisabled = isInputDisabled(loading, hasSuccess);
  const submitDisabled = isSubmitDisabled(loading, inviteCode, hasSuccess);
  const buttonText = getSubmitButtonText(loading);
  const buttonIcon = getSubmitIcon(loading);
  const copy = getInviteCopy(mode);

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
                {copy.title}
              </Typography>
              <Typography variant="body2" color="text.secondary">
                {copy.subtitle}
              </Typography>
            </Box>

            <ToggleButtonGroup
              exclusive
              fullWidth
              value={mode}
              disabled={inputDisabled}
              onChange={(_event, newValue) => handleModeChange(newValue)}
              aria-label="Invite type"
            >
              <ToggleButton value="profile">Scout Share Invite</ToggleButton>
              <ToggleButton value="unit">Unit Admin Invite</ToggleButton>
              <ToggleButton value="unit-campaign">Unit Campaign Invite</ToggleButton>
            </ToggleButtonGroup>

            {mode === 'unit-campaign' ? (
              <UnitCampaignJoinFlow initialCode={urlCode} />
            ) : (
              <>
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
                      onChange={(e) => {
                        rotateUnitIdempotencyKey();
                        setInviteCode(e.target.value.toUpperCase());
                      }}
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
              </>
            )}

            <Box
              sx={{
                p: 2,
                bgcolor: 'action.hover',
                borderRadius: 1,
              }}
            >
              <Typography variant="caption" color="text.secondary">
                <strong>Don't have an invite code?</strong> {getInviteHelpText(mode)}
              </Typography>
            </Box>
          </Stack>
        </CardContent>
      </Card>
    </Box>
  );
};

/* eslint-disable react-refresh/only-export-components -- Helper functions exported for unit testing */
export {
  normalizeCodeParam,
  resolveInviteMode,
  buildAcceptInvitePath,
  getInviteCopy,
  getInviteHelpText,
  isModeLoading,
  buildSuccessMessage,
  buildUnitSuccessMessage,
  buildUnitRedirectPath,
  getRedeemErrorMessage,
  isCodeEmpty,
  isInputDisabled,
  isSubmitDisabled,
  getSubmitButtonText,
};
/* eslint-enable react-refresh/only-export-components */
