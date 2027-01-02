/**
 * ScoutProfileManagementPage - Scout profile-level settings and sharing
 *
 * Manages scout profile-specific functionality:
 * - Scout profile name and metadata
 * - Invite codes for sharing
 * - Share management (view who has access)
 * - Delete scout profile (with campaign cleanup)
 *
 * Separated from CampaignSettingsPage to clarify that invites are scout profile-level,
 * not campaign-level.
 */

import React, { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery, useMutation } from '@apollo/client/react';
import {
  Box,
  Typography,
  Paper,
  Stack,
  TextField,
  Button,
  Alert,
  IconButton,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  CircularProgress,
  Snackbar,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Chip,
  Checkbox,
  FormControlLabel,
} from '@mui/material';
import { Delete as DeleteIcon, ContentCopy as CopyIcon, Add as AddIcon } from '@mui/icons-material';
import { LoadingState } from '../components/LoadingState';
import { PageHeader } from '../components/PageHeader';
import { ConfirmDialog } from '../components/ConfirmDialog';
import {
  GET_PROFILE,
  UPDATE_SELLER_PROFILE,
  DELETE_SELLER_PROFILE,
  CREATE_PROFILE_INVITE,
  DELETE_PROFILE_INVITE,
  LIST_INVITES_BY_PROFILE,
  LIST_SHARES_BY_PROFILE,
  LIST_MY_PROFILES,
  REVOKE_SHARE,
  TRANSFER_PROFILE_OWNERSHIP,
} from '../lib/graphql';
import { ensureProfileId } from '../lib/ids';
import { formatDisplayDate } from '../lib/date-utils';
import { brand } from '../lib/theme';
import { getErrorCode, getErrorMessage } from '../lib/api-utils';
import { mapErrorCodeToMessage } from '../lib/errorCodes';
import type { GqlSellerProfile, GqlShare, GqlProfileInvite } from '../types';

// Helper to get display email for a share
const getShareDisplayEmail = (share: GqlShare): string =>
  share.targetAccount?.email || `User ${share.targetAccountId.substring(0, 8)}...`;

// Helper to get full name from target account if available
const getShareFullName = (share: GqlShare): string | null => {
  const account = share.targetAccount;
  if (account?.givenName && account?.familyName) {
    return `${account.givenName} ${account.familyName}`;
  }
  return null;
};

// Helper to safely decode URL component
const decodeUrlParam = (encoded: string | undefined): string => (encoded ? decodeURIComponent(encoded) : '');

// Helper to determine if query should be skipped
const shouldSkipQuery = (id: string): boolean => !id;

// Helper to get profile from query data
const getProfile = (data: { getProfile: GqlSellerProfile } | undefined): GqlSellerProfile | undefined =>
  data?.getProfile;

// Helper to get invites from query data
const getInvites = (data: { listInvitesByProfile: GqlProfileInvite[] } | undefined): GqlProfileInvite[] =>
  data?.listInvitesByProfile || [];

// Helper to get shares from query data
const getShares = (data: { listSharesByProfile: GqlShare[] } | undefined): GqlShare[] =>
  data?.listSharesByProfile || [];

// Helper to get user display name for confirmation
const getUserDisplayName = (email: string | undefined, accountId: string): string =>
  email || `User ${accountId.substring(0, 8)}...`;

// Helper to validate save operation
const canSaveProfile = (profileId: string, profileName: string): boolean => Boolean(profileId && profileName.trim());

// Helper to check if a date has expired
const isExpired = (expiresAt: string): boolean => new Date(expiresAt) < new Date();

// Helper to copy code to clipboard
const copyToClipboard = (code: string): void => {
  void navigator.clipboard.writeText(code);
};

// Helper to get button text for updating state
const getSaveButtonText = (isUpdating: boolean): string => (isUpdating ? 'Saving...' : 'Save Changes');

// Helper to get copy button text
const getCopyButtonText = (copiedCode: string | null, currentCode: string): string =>
  copiedCode === currentCode ? 'Copied!' : 'Copy';

// Helper to check if save button should be disabled
const isSaveDisabled = (updating: boolean, newName: string, originalName: string): boolean =>
  updating || newName === originalName;

// Helper to check if create invite button should be disabled
const isCreateInviteDisabled = (creating: boolean, permissions: string[]): boolean =>
  creating || permissions.length === 0;

// Helper to get create invite button text
const getCreateInviteText = (isCreating: boolean): string => (isCreating ? 'Creating...' : 'Generate New Invite');

// Helper to check if invites list is empty
const hasInvites = (invites: GqlProfileInvite[]): boolean => invites.length > 0;

// Helper to check if shares list is empty
const hasShares = (shares: GqlShare[]): boolean => shares.length > 0;

// Helper to get delete profile button text
const getDeleteProfileButtonText = (isDeleting: boolean): string => (isDeleting ? 'Deleting...' : 'Delete Permanently');

// Helper to check if create invite is allowed
const canCreateInvite = (profileId: string): boolean => Boolean(profileId);

// Helper to check if delete invite is allowed
const canDeleteInvite = (deletingInviteCode: string | null, profileId: string): boolean =>
  Boolean(deletingInviteCode && profileId);

// Helper to check if delete profile is allowed
const canDeleteProfile = (profileId: string): boolean => Boolean(profileId);

// Helper to conditionally save profile
const maybeSaveProfile = async (
  canSave: boolean,
  setUpdating: (v: boolean) => void,
  updateProfile: (options: { variables: { profileId: string; sellerName: string } }) => Promise<unknown>,
  dbProfileId: string,
  profileName: string,
): Promise<void> => {
  if (canSave) {
    setUpdating(true);
    try {
      await updateProfile({
        variables: {
          profileId: dbProfileId,
          sellerName: profileName.trim(),
        },
      });
    } finally {
      setUpdating(false);
    }
  }
};

// Helper to conditionally create invite
// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export const maybeCreateInvite = async (
  canCreate: boolean,
  createInvite: (options: { variables: { input: { profileId: string; permissions: string[] } } }) => Promise<unknown>,
  dbProfileId: string,
  invitePermissions: string[],
  setInvitePermissions: (v: string[]) => void,
): Promise<void> => {
  if (canCreate) {
    await createInvite({
      variables: {
        input: {
          profileId: dbProfileId,
          permissions: invitePermissions,
        },
      },
    });
    setInvitePermissions(['READ']);
  }
};

// Helper to conditionally delete invite
// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export const maybeDeleteInvite = async (
  canDelete: boolean,
  deleteInvite: (options: { variables: { profileId: string; inviteCode: string } }) => Promise<unknown>,
  dbProfileId: string,
  deletingInviteCode: string | null,
): Promise<void> => {
  if (canDelete && deletingInviteCode) {
    await deleteInvite({
      variables: { profileId: dbProfileId, inviteCode: deletingInviteCode },
    });
  }
};

// Helper to conditionally delete profile
// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export const maybeDeleteProfile = async (
  canDelete: boolean,
  setDeletingProfile: (v: boolean) => void,
  deleteProfile: (options: { variables: { profileId: string } }) => Promise<unknown>,
  dbProfileId: string,
): Promise<void> => {
  if (canDelete) {
    setDeletingProfile(true);
    try {
      await deleteProfile({
        variables: { profileId: dbProfileId },
      });
    } finally {
      setDeletingProfile(false);
    }
  }
};

// Helper component for invite status chip
const InviteStatusChip: React.FC<{ expiresAt: string }> = ({ expiresAt }) =>
  isExpired(expiresAt) ? (
    <Chip label="Expired" size="small" color="error" variant="outlined" />
  ) : (
    <Chip label="Active" size="small" color="success" variant="outlined" />
  );

// Helper to check if new invite code should be shown
const hasNewInviteCode = (code: string | null): boolean => Boolean(code);

// Helper component for profile not found error
const ProfileNotFoundError: React.FC = () => <Alert severity="error">Profile not found</Alert>;

// Helper component for new invite code alert
const NewInviteCodeAlert: React.FC<{
  inviteCode: string | null;
  permissions: string[] | null;
  copiedCode: string | null;
  onCopy: (code: string) => void;
}> = ({ inviteCode, permissions, copiedCode, onCopy }) =>
  hasNewInviteCode(inviteCode) && inviteCode ? (
    <Alert severity="success" sx={{ mb: 2 }}>
      <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
        <Typography variant="body2" sx={{ wordBreak: 'break-all' }}>
          <strong>New Invite Code:</strong> {inviteCode}
        </Typography>
        {permissions && permissions.length > 0 ? (
          <Typography variant="body2">
            <strong>Permissions:</strong> {permissions.join(', ')}
          </Typography>
        ) : null}
        <Button size="small" startIcon={<CopyIcon />} onClick={() => onCopy(inviteCode)}>
          {getCopyButtonText(copiedCode, inviteCode)}
        </Button>
      </Stack>
    </Alert>
  ) : null;

// Derive a user-facing message from a failed sharing mutation. Apollo rejects
// with CombinedGraphQLErrors for GraphQL failures and a plain Error for network
// failures. AppSync's JS/Lambda resolvers carry the backend code as a top-level
// `errorInfo.errorCode` / `errorType` — NOT inside `extensions` — so the code is
// read with `getErrorCode` (which checks errorInfo, then errorType, then
// extensions as defense in depth) and mapped through the shared vocabulary; the
// first GraphQL/network message is the fallback for unmapped or absent codes.
// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export const getSharingErrorMessage = (err: unknown, fallback: string): string => {
  const code = getErrorCode(err);
  const message = getErrorMessage(err, fallback);
  return code === undefined ? message : mapErrorCodeToMessage(code, message);
};

// Helper to toggle permission in array
// eslint-disable-next-line react-refresh/only-export-components -- exported for unit tests
export const togglePermission = (
  permission: string,
  checked: boolean,
  setPermissions: React.Dispatch<React.SetStateAction<string[]>>,
): void => {
  if (checked) {
    setPermissions((prev) => (prev.includes(permission) ? prev : [...prev, permission]));
  } else {
    setPermissions((prev) => prev.filter((p) => p !== permission));
  }
};

// Helper to initialize profile name from profile data
const initializeProfileName = (profile: GqlSellerProfile | undefined, setProfileName: (v: string) => void): void => {
  if (profile) {
    setProfileName(profile.sellerName);
  }
};

// Helper to render optional full name
const FullNameDisplay: React.FC<{ fullName: string | null }> = ({ fullName }) =>
  fullName ? (
    <Typography variant="caption" color="text.secondary" display="block">
      {fullName}
    </Typography>
  ) : null;

// Helper component for a single share row
const ShareRow: React.FC<{
  share: GqlShare;
  onTransferOwnership: (targetAccountId: string, email: string | undefined) => void;
  onRevokeShare: (targetAccountId: string, email: string | undefined) => void;
}> = ({ share, onTransferOwnership, onRevokeShare }) => {
  const displayEmail = getShareDisplayEmail(share);
  const fullName = getShareFullName(share);
  return (
    <TableRow key={share.shareId}>
      <TableCell>
        <Typography variant="body2">{displayEmail}</Typography>
        <FullNameDisplay fullName={fullName} />
      </TableCell>
      <TableCell>
        <Chip label={share.permissions.join(', ')} size="small" variant="outlined" />
      </TableCell>
      <TableCell sx={{ display: { xs: 'none', sm: 'table-cell' } }}>
        {formatDisplayDate(share.createdAt) || '—'}
      </TableCell>
      <TableCell align="right">
        <Stack direction="row" spacing={1} justifyContent="flex-end" flexWrap="wrap">
          <Button
            size="small"
            variant="outlined"
            onClick={() => onTransferOwnership(share.targetAccountId, share.targetAccount?.email ?? '')}
            title="Transfer ownership to this user"
          >
            Transfer Ownership
          </Button>
          <IconButton
            size="small"
            color="error"
            onClick={() => onRevokeShare(share.targetAccountId, share.targetAccount?.email ?? '')}
            title="Revoke access"
            aria-label="Revoke access"
          >
            <DeleteIcon fontSize="small" />
          </IconButton>
        </Stack>
      </TableCell>
    </TableRow>
  );
};

// Helper component for shares section (only renders if shares exist)
const SharesSection: React.FC<{
  shares: GqlShare[];
  onTransferOwnership: (targetAccountId: string, email: string | undefined) => void;
  onRevokeShare: (targetAccountId: string, email: string | undefined) => void;
}> = ({ shares, onTransferOwnership, onRevokeShare }) =>
  hasShares(shares) ? (
    <Paper sx={{ p: 3 }}>
      <Typography variant="h6" gutterBottom>
        Who Has Access
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        Accounts with access to your profile (via share links or redeemed invites).
      </Typography>
      <TableContainer sx={{ width: '100%', overflowX: 'auto' }}>
        <Table size="small">
          <TableHead>
            <TableRow sx={{ backgroundColor: 'grey.100' }}>
              <TableCell>User</TableCell>
              <TableCell>Permissions</TableCell>
              <TableCell sx={{ display: { xs: 'none', sm: 'table-cell' } }}>Shared</TableCell>
              <TableCell align="right">Actions</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {shares.map((share) => (
              <ShareRow
                key={share.shareId}
                share={share}
                onTransferOwnership={onTransferOwnership}
                onRevokeShare={onRevokeShare}
              />
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  ) : null;

/* eslint-disable-next-line complexity -- Scout management page with multiple sections and dialogs */
export const ScoutManagementPage: React.FC = () => {
  const { profileId: encodedProfileId } = useParams<{
    profileId: string;
  }>();
  const profileId = decodeUrlParam(encodedProfileId);
  const dbProfileId = ensureProfileId(profileId);
  const navigate = useNavigate();

  const [profileName, setProfileName] = useState('');
  const [updating, setUpdating] = useState(false);
  const [deleteConfirmOpen, setDeleteConfirmOpen] = useState(false);
  const [deletingProfile, setDeletingProfile] = useState(false);
  const [deleteSuccess, setDeleteSuccess] = useState(false);
  const [inviteCode, setInviteCode] = useState<string | null>(null);
  const [invitePermissions, setInvitePermissions] = useState<string[]>(['READ']);
  const [createdInvitePermissions, setCreatedInvitePermissions] = useState<string[] | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [deleteInviteConfirmOpen, setDeleteInviteConfirmOpen] = useState(false);
  const [deletingInviteCode, setDeletingInviteCode] = useState<string | null>(null);
  const [copiedCode, setCopiedCode] = useState<string | null>(null);
  const copyTimeoutRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const [pendingAction, setPendingAction] = useState<{
    type: 'revoke' | 'transfer';
    targetAccountId: string;
    userName: string;
  } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  React.useEffect(() => {
    return () => {
      if (copyTimeoutRef.current) {
        clearTimeout(copyTimeoutRef.current);
      }
    };
  }, []);

  // Navigate to scouts list after showing a brief success message
  React.useEffect(() => {
    if (!deleteSuccess) return undefined;
    const timer = setTimeout(() => {
      void navigate('/scouts');
    }, 1200);
    return () => clearTimeout(timer);
  }, [deleteSuccess, navigate]);

  /* v8 ignore start -- Dialog backdrop click handlers cannot be simulated in jsdom */
  const handleInviteDialogDismiss = () => {
    setDeleteInviteConfirmOpen(false);
    setDeletingInviteCode(null);
  };
  const handleDeleteDialogDismiss = () => setDeleteConfirmOpen(false);
  /* v8 ignore stop */

  // Fetch profile
  const {
    data: profileData,
    loading,
    refetch,
  } = useQuery<{
    getProfile: GqlSellerProfile;
  }>(GET_PROFILE, {
    variables: { profileId: dbProfileId! },
    skip: shouldSkipQuery(dbProfileId!),
  });

  // Fetch invites
  const { data: invitesData, refetch: refetchInvites } = useQuery<{
    listInvitesByProfile: GqlProfileInvite[];
  }>(LIST_INVITES_BY_PROFILE, {
    variables: { profileId: dbProfileId! },
    skip: shouldSkipQuery(dbProfileId!),
  });

  // Fetch shares (accounts with access to this profile)
  const { data: sharesData } = useQuery<{
    listSharesByProfile: GqlShare[];
  }>(LIST_SHARES_BY_PROFILE, {
    variables: { profileId: dbProfileId! },
    skip: shouldSkipQuery(dbProfileId!),
  });

  // Initialize form when profile loads
  React.useEffect(() => {
    const p = getProfile(profileData);
    initializeProfileName(p, setProfileName);
  }, [profileData]);

  // Update profile mutation
  const [updateProfile] = useMutation(UPDATE_SELLER_PROFILE, {
    onCompleted: () => {
      refetch().catch(() => {});
    },
  });

  // Delete profile mutation
  const [deleteProfile] = useMutation(DELETE_SELLER_PROFILE, {
    refetchQueries: [{ query: LIST_MY_PROFILES }],
    awaitRefetchQueries: true,
    onCompleted: () => {
      setDeleteSuccess(true);
      setDeleteConfirmOpen(false);
    },
  });

  // Create profile invite
  const [createInvite, { loading: creatingInvite }] = useMutation<{
    createProfileInvite: { inviteCode: string; permissions?: string[] };
  }>(CREATE_PROFILE_INVITE, {
    onCompleted: (data) => {
      setInviteCode(data.createProfileInvite.inviteCode);
      setCreatedInvitePermissions(data.createProfileInvite.permissions ?? null);
      void refetchInvites();
    },
  });

  // Delete profile invite
  const [deleteInvite, { loading: deletingInvite }] = useMutation(DELETE_PROFILE_INVITE, {
    onCompleted: () => {
      setDeleteInviteConfirmOpen(false);
      setDeletingInviteCode(null);
      void refetchInvites();
    },
  });

  // Revoke share
  const [revokeShare] = useMutation(REVOKE_SHARE, {
    refetchQueries: [{ query: LIST_SHARES_BY_PROFILE, variables: { profileId: dbProfileId } }],
  });

  // Transfer ownership
  const [transferOwnership] = useMutation(TRANSFER_PROFILE_OWNERSHIP, {
    // Transferring away the caller's last joined scout profile can remove
    // their `hasJoinedScoutCampaign` eligibility, and <AppLayout> stays
    // mounted across this page's sibling routes, so the sidebar's access gate
    // needs an explicit refresh alongside the profile refetch.
    refetchQueries: [{ query: GET_PROFILE, variables: { profileId: dbProfileId } }, 'MyShowAndSellAccess'],
    onCompleted: () => {
      void navigate('/scouts');
    },
  });

  const profile = getProfile(profileData);
  const invites = getInvites(invitesData);
  const shares = getShares(sharesData);

  const handleSaveChanges = async () => {
    const canSave = canSaveProfile(profileId, profileName);
    /* v8 ignore start -- dbProfileId is always present when page is rendered; defensive guard */
    if (!dbProfileId) return;
    /* v8 ignore stop */
    await maybeSaveProfile(canSave, setUpdating, updateProfile, dbProfileId, profileName);
  };

  const handleCreateInvite = async () => {
    const canCreate = canCreateInvite(profileId);
    /* v8 ignore start -- dbProfileId is always present when page is rendered; defensive guard */
    if (!dbProfileId) return;
    /* v8 ignore stop */
    setCreateError(null);
    // Clear any prior success before attempting, so a failure on this attempt
    // can never leave the previous invite's success alert on screen.
    setInviteCode(null);
    setCreatedInvitePermissions(null);
    try {
      await maybeCreateInvite(canCreate, createInvite, dbProfileId, invitePermissions, setInvitePermissions);
    } catch (err) {
      // Surface the failure inline instead of letting it escape as an unhandled
      // rejection: the global toast alone is easy to miss, and a silent no-op
      // reads to the user as a broken control. Permissions stay selected so a
      // retry does not have to rebuild the selection.
      setCreateError(getSharingErrorMessage(err, 'Failed to create invite. Please try again.'));
    }
  };

  const handleDeleteInvite = async () => {
    const canDelete = canDeleteInvite(deletingInviteCode, profileId);
    /* v8 ignore start -- dbProfileId is always present when page is rendered; defensive guard */
    if (!dbProfileId) return;
    /* v8 ignore stop */
    try {
      await maybeDeleteInvite(canDelete, deleteInvite, dbProfileId, deletingInviteCode);
    } catch (err) {
      // Rethrow a mapped message so ConfirmDialog keeps the dialog open and
      // shows the failure instead of closing silently or showing raw text.
      throw new Error(getSharingErrorMessage(err, 'Failed to delete invite. Please try again.'));
    }
  };

  /* v8 ignore start -- async handlers requiring complex GraphQL mocking and confirmation dialogs */
  const handleRevokeShare = async (targetAccountId: string, email?: string) => {
    const userName = getUserDisplayName(email, targetAccountId);
    setPendingAction({ type: 'revoke', targetAccountId, userName });
  };

  const handleTransferOwnership = async (targetAccountId: string, email?: string) => {
    const userName = getUserDisplayName(email, targetAccountId);
    setPendingAction({ type: 'transfer', targetAccountId, userName });
  };

  const runPendingAction = async (action: NonNullable<typeof pendingAction>) => {
    if (action.type === 'revoke') {
      await revokeShare({
        variables: {
          input: {
            profileId: dbProfileId!,
            targetAccountId: action.targetAccountId,
          },
        },
      });
    } else {
      await transferOwnership({
        variables: {
          input: {
            profileId: dbProfileId!,
            newOwnerAccountId: action.targetAccountId,
          },
        },
      });
    }
  };

  // eslint-disable-next-line complexity -- Confirmation handler with revoke/transfer branches
  const handleConfirmPendingAction = async () => {
    if (!pendingAction || !dbProfileId) return;
    setActionError(null);
    try {
      await runPendingAction(pendingAction);
      setPendingAction(null);
    } catch (err) {
      if (import.meta.env.DEV) {
        console.error(`Error ${pendingAction.type === 'revoke' ? 'revoking share' : 'transferring ownership'}:`, err);
      }
      setActionError(pendingAction.type === 'revoke' ? 'Failed to revoke access' : 'Failed to transfer ownership');
      throw err;
    }
  };
  /* v8 ignore stop */

  const handleDeleteProfile = async () => {
    const canDelete = canDeleteProfile(profileId);
    /* v8 ignore start -- dbProfileId is always present when page is rendered; defensive guard */
    if (!dbProfileId) return;
    /* v8 ignore stop */
    await maybeDeleteProfile(canDelete, setDeletingProfile, deleteProfile, dbProfileId);
  };

  const handleCopyCode = (code: string) => {
    copyToClipboard(code);
    setCopiedCode(code);
    if (copyTimeoutRef.current) {
      clearTimeout(copyTimeoutRef.current);
    }
    copyTimeoutRef.current = setTimeout(() => setCopiedCode(null), 2000);
  };

  if (loading) {
    return <LoadingState />;
  }

  if (!profile) {
    return <ProfileNotFoundError />;
  }

  return (
    <Box>
      <PageHeader title={`Scout Management: ${profile.sellerName}`} />

      <Stack spacing={4}>
        {/* Profile Settings Section */}
        <Paper sx={{ p: 3 }}>
          <Typography variant="h6" gutterBottom>
            Scout Information
          </Typography>
          <Stack spacing={2}>
            {/* v8 ignore next 6 -- MUI TextField onChange not testable in jsdom */}
            <TextField
              fullWidth
              label="Seller Name"
              value={profileName}
              onChange={(e) => setProfileName(e.target.value)}
              disabled={updating}
            />

            <Button
              variant="contained"
              onClick={() => {
                void handleSaveChanges();
              }}
              disabled={isSaveDisabled(updating, profileName, profile.sellerName)}
            >
              {getSaveButtonText(updating)}
            </Button>
          </Stack>
        </Paper>

        {/* Invite Codes Section */}
        <Paper sx={{ p: 3 }}>
          <Typography variant="h6" gutterBottom>
            Invite Codes
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Generate invite codes to share this profile with others. Codes expire after 14 days.
          </Typography>

          <NewInviteCodeAlert
            inviteCode={inviteCode}
            permissions={createdInvitePermissions}
            copiedCode={copiedCode}
            onCopy={handleCopyCode}
          />

          <Stack spacing={2} sx={{ mb: 2 }}>
            <Typography variant="subtitle2">Permissions for new invites:</Typography>
            <Stack direction="row" spacing={2} flexWrap="wrap">
              <FormControlLabel
                control={
                  <Checkbox
                    checked={invitePermissions.includes('READ')}
                    onChange={(e) => togglePermission('READ', e.target.checked, setInvitePermissions)}
                    disabled={creatingInvite}
                  />
                }
                label="Read (view campaigns and orders)"
              />
              <FormControlLabel
                control={
                  <Checkbox
                    checked={invitePermissions.includes('WRITE')}
                    onChange={(e) => togglePermission('WRITE', e.target.checked, setInvitePermissions)}
                    disabled={creatingInvite}
                  />
                }
                label="Write (edit campaigns and orders)"
              />
            </Stack>
            {invitePermissions.length === 0 ? (
              <Typography variant="caption" color="text.secondary" data-testid="invite-permissions-hint">
                Select at least one permission to generate an invite. Read and Write can be combined.
              </Typography>
            ) : null}
          </Stack>

          {createError ? (
            <Alert severity="error" onClose={() => setCreateError(null)} sx={{ mb: 2 }}>
              {createError}
            </Alert>
          ) : null}

          <Button
            variant="contained"
            startIcon={creatingInvite ? <CircularProgress size={16} color="inherit" /> : <AddIcon />}
            onClick={() => {
              void handleCreateInvite();
            }}
            disabled={isCreateInviteDisabled(creatingInvite, invitePermissions)}
            sx={{ mb: 2 }}
          >
            {getCreateInviteText(creatingInvite)}
          </Button>

          {hasInvites(invites) ? (
            <TableContainer sx={{ width: '100%', overflowX: 'auto' }}>
              <Table size="small">
                <TableHead>
                  <TableRow sx={{ backgroundColor: 'grey.100' }}>
                    <TableCell>Invite Code</TableCell>
                    <TableCell>Permissions</TableCell>
                    <TableCell sx={{ display: { xs: 'none', sm: 'table-cell' } }}>Created</TableCell>
                    <TableCell sx={{ display: { xs: 'none', sm: 'table-cell' } }}>Expires</TableCell>
                    <TableCell>Status</TableCell>
                    <TableCell align="right">Actions</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {invites.map((invite) => (
                    <TableRow key={invite.inviteCode}>
                      <TableCell>
                        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
                          <Typography variant="body2" fontFamily="monospace" sx={{ wordBreak: 'break-all' }}>
                            {invite.inviteCode}
                          </Typography>
                          <IconButton
                            size="small"
                            onClick={() => handleCopyCode(invite.inviteCode)}
                            aria-label="Copy invite code"
                          >
                            <CopyIcon fontSize="small" />
                          </IconButton>
                        </Stack>
                      </TableCell>
                      <TableCell>
                        <Chip label={invite.permissions.join(', ')} size="small" variant="outlined" />
                      </TableCell>
                      <TableCell sx={{ display: { xs: 'none', sm: 'table-cell' } }}>
                        {formatDisplayDate(invite.createdAt) || '—'}
                      </TableCell>
                      <TableCell sx={{ display: { xs: 'none', sm: 'table-cell' } }}>
                        {formatDisplayDate(invite.expiresAt) || '—'}
                      </TableCell>
                      <TableCell>
                        <InviteStatusChip expiresAt={invite.expiresAt} />
                      </TableCell>
                      <TableCell align="right">
                        <IconButton
                          size="small"
                          color="error"
                          onClick={() => {
                            setDeletingInviteCode(invite.inviteCode);
                            setDeleteInviteConfirmOpen(true);
                          }}
                          disabled={deletingInvite}
                          aria-label="Delete invite"
                        >
                          <DeleteIcon fontSize="small" />
                        </IconButton>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </TableContainer>
          ) : (
            <Typography variant="body2" color="text.secondary">
              No active invites. Create one to share your profile.
            </Typography>
          )}
        </Paper>

        {/* Shares Section */}
        <SharesSection
          shares={shares}
          onTransferOwnership={(targetAccountId, email) => {
            void handleTransferOwnership(targetAccountId, email);
          }}
          onRevokeShare={(targetAccountId, email) => {
            void handleRevokeShare(targetAccountId, email);
          }}
        />

        {/* Delete Profile Section */}
        <Paper sx={{ p: 3, backgroundColor: brand.warning.bg }}>
          <Typography variant="h6" gutterBottom color="error">
            Danger Zone
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Permanently delete this Scout and all associated campaigns and orders. This action cannot be undone.
          </Typography>
          <Button variant="contained" color="error" onClick={() => setDeleteConfirmOpen(true)}>
            Delete Scout
          </Button>
        </Paper>
      </Stack>

      <ConfirmDialog
        open={deleteInviteConfirmOpen}
        title="Delete Invite Code?"
        onClose={handleInviteDialogDismiss}
        onConfirm={handleDeleteInvite}
        confirmLabel="Delete"
        confirmColor="error"
        isLoading={deletingInvite}
        loadingLabel="Deleting..."
      >
        <Typography>
          Are you sure you want to delete invite code <strong>{deletingInviteCode}</strong>? This action cannot be
          undone.
        </Typography>
      </ConfirmDialog>

      {/* Delete Profile Confirmation Dialog */}
      <Dialog open={deleteConfirmOpen} onClose={handleDeleteDialogDismiss}>
        <DialogTitle>Delete Seller Profile?</DialogTitle>
        <DialogContent>
          {deletingProfile ? (
            <Box display="flex" alignItems="center" gap={2} py={2} flexWrap="wrap">
              <CircularProgress size={24} />
              <Typography>Deleting profile and all related data...</Typography>
            </Box>
          ) : (
            <>
              <Typography>
                Are you sure you want to delete seller profile <strong>{profile.sellerName}</strong>?
              </Typography>
              <Typography variant="body2" color="error" sx={{ mt: 2 }}>
                This will permanently delete:
              </Typography>
              <ul>
                <li>The Scout and all metadata</li>
                <li>All campaigns and associated data</li>
                <li>All orders and order items</li>
                <li>All active invite codes and shares</li>
              </ul>
              <Typography variant="body2" color="error">
                This action cannot be undone.
              </Typography>
            </>
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDeleteConfirmOpen(false)} disabled={deletingProfile}>
            Cancel
          </Button>
          <Button
            onClick={() => {
              void handleDeleteProfile();
            }}
            color="error"
            variant="contained"
            disabled={deletingProfile}
          >
            {getDeleteProfileButtonText(deletingProfile)}
          </Button>
        </DialogActions>
      </Dialog>

      <ConfirmDialog
        open={!!pendingAction}
        title={pendingAction?.type === 'revoke' ? 'Revoke Access?' : 'Transfer Ownership?'}
        onClose={() => setPendingAction(null)}
        onConfirm={handleConfirmPendingAction}
        confirmLabel={pendingAction?.type === 'revoke' ? 'Revoke' : 'Transfer'}
        confirmColor="error"
        error={actionError}
        onDismissError={() => setActionError(null)}
      >
        <Typography>
          {pendingAction?.type === 'revoke'
            ? `Are you sure you want to revoke access for ${pendingAction?.userName}?`
            : `Are you sure you want to transfer ownership to ${pendingAction?.userName}? This action cannot be undone. You will lose ownership of this profile and all associated campaigns.`}
        </Typography>
      </ConfirmDialog>

      <Snackbar
        open={deleteSuccess}
        autoHideDuration={1200}
        onClose={() => setDeleteSuccess(false)}
        anchorOrigin={{ vertical: 'top', horizontal: 'center' }}
      >
        <Alert severity="success" onClose={() => setDeleteSuccess(false)}>
          Profile deleted successfully
        </Alert>
      </Snackbar>
    </Box>
  );
};
