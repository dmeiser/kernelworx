import { useEffect } from 'react';
import { useQuery, useMutation } from '@apollo/client/react';
import { Box, Alert } from '@mui/material';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';
import { GET_MY_ACCOUNT, UPDATE_MY_ACCOUNT } from '../lib/graphql';
import { usePasswordChange, useMfa, usePasskeys, useEmailUpdate, useProfileEdit } from '../hooks';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { PageHeader } from '../components/PageHeader';
import {
  PasswordSection,
  MfaSection,
  PasskeySection,
  AccountInfoSection,
  EditProfileDialog,
  ChangeEmailDialog,
  DeleteAccountSection,
} from '../components/settings';

interface Account {
  accountId: string;
  email: string;
  givenName?: string;
  familyName?: string;
  city?: string;
  state?: string;
  unitType?: string;
  unitNumber?: number | null;
  isAdmin: boolean;
  createdAt: string;
  updatedAt: string;
}

const createUpdateCompletedHandler = (
  profileHook: ReturnType<typeof useProfileEdit>,
  refetch: () => Promise<unknown>,
) => {
  return () => {
    profileHook.setUpdateSuccess(true);
    profileHook.setUpdateError(null);
    profileHook.setEditDialogOpen(false);
    void refetch().catch(() => {});
  };
};

const createUpdateErrorHandler = (profileHook: ReturnType<typeof useProfileEdit>) => {
  return (err: Error) => {
    profileHook.setUpdateError(err.message);
    profileHook.setUpdateSuccess(false);
  };
};

const mergeAccountData = (
  graphqlAccount: Account | undefined,
  authAccount: { isAdmin: boolean } | null,
): Account | undefined => {
  if (!authAccount) return graphqlAccount;
  return graphqlAccount ? { ...graphqlAccount, isAdmin: authAccount.isAdmin } : undefined;
};

const emptyToNull = (value: string | undefined): string | null => value || null;

const parseUnitNumber = (value: string | undefined): number | null => (value ? parseInt(value, 10) : null);

const buildProfileInput = (profileHook: ReturnType<typeof useProfileEdit>) => ({
  givenName: emptyToNull(profileHook.givenName),
  familyName: emptyToNull(profileHook.familyName),
  city: emptyToNull(profileHook.city),
  state: emptyToNull(profileHook.state),
  unitType: emptyToNull(profileHook.unitType),
  unitNumber: parseUnitNumber(profileHook.unitNumber),
});

const getAccountFromData = (data: { getMyAccount: Account } | undefined): Account | undefined => data?.getMyAccount;

const getAccountEmail = (account: Account | undefined): string | undefined => account?.email;

const getAccountIsAdmin = (account: Account | undefined): boolean => Boolean(account?.isAdmin);

const SuccessAlert: React.FC<{ show: boolean }> = ({ show }) =>
  show ? (
    <Alert severity="success" sx={{ mb: 2 }}>
      Profile updated successfully
    </Alert>
  ) : null;

const UpdateErrorAlert: React.FC<{ error: string | null }> = ({ error }) =>
  error ? (
    <Alert severity="error" sx={{ mb: 2 }}>
      Failed to update profile: {error}
    </Alert>
  ) : null;

export const UserSettingsPage: React.FC = () => {
  const navigate = useNavigate();
  const { logout, account: authAccount } = useAuth();

  const passwordHook = usePasswordChange();
  const mfaHook = useMfa();
  const passkeyHook = usePasskeys();
  const emailHook = useEmailUpdate();
  const profileHook = useProfileEdit();

  const { checkMfaStatus } = mfaHook;
  const { loadPasskeys } = passkeyHook;
  const { updateSuccess, setUpdateSuccess } = profileHook;

  const {
    data: accountData,
    loading: accountLoading,
    error: accountError,
    refetch,
  } = useQuery<{ getMyAccount: Account }>(GET_MY_ACCOUNT);

  const [updateMyAccount, { loading: updating }] = useMutation(UPDATE_MY_ACCOUNT, {
    onCompleted: createUpdateCompletedHandler(profileHook, refetch),
    onError: createUpdateErrorHandler(profileHook),
  });

  const account = mergeAccountData(getAccountFromData(accountData), authAccount);
  const isAdmin = getAccountIsAdmin(account);

  useEffect(() => {
    void checkMfaStatus();
    void loadPasskeys();
  }, [checkMfaStatus, loadPasskeys]);

  useEffect(() => {
    if (!updateSuccess) return;
    const timer = setTimeout(() => setUpdateSuccess(false), 3000);
    return () => clearTimeout(timer);
  }, [updateSuccess, setUpdateSuccess]);

  const handleSetupMFA = () => {
    void mfaHook.handleSetupMFA();
  };

  const handleRegisterPasskey = () => {
    void passkeyHook.handleRegisterPasskey();
  };

  const handleRequestEmailUpdate = () => emailHook.handleRequestEmailUpdate(getAccountEmail(account));

  const handleConfirmEmailUpdate = () => {
    void emailHook.handleConfirmEmailUpdate(logout, (path) => {
      void navigate(path);
    });
  };

  const handleOpenEditDialog = () => profileHook.handleOpenEditDialog(account);

  const handleSaveProfile = async () => {
    await updateMyAccount({
      variables: { input: buildProfileInput(profileHook) },
    });
  };

  const handleAccountDeleted = async () => {
    await logout();
    void navigate('/');
  };

  if (accountLoading) {
    return <LoadingState />;
  }

  if (accountError) {
    return <ErrorAlert message={`Failed to load account information: ${accountError.message}`} />;
  }

  return (
    <Box>
      <PageHeader
        title="User Settings"
        backButton={{
          onClick: () => {
            void navigate('/settings');
          },
          label: 'Back',
          'aria-label': 'Back to settings',
        }}
      />

      <SuccessAlert show={profileHook.updateSuccess} />
      <UpdateErrorAlert error={profileHook.updateError} />

      <AccountInfoSection
        account={account}
        onEditProfile={handleOpenEditDialog}
        onChangeEmail={emailHook.handleOpenEmailDialog}
      />

      <PasswordSection hook={passwordHook} />

      <MfaSection mfaHook={mfaHook} onSetupMFA={handleSetupMFA} isAdmin={isAdmin} />

      <PasskeySection passkeyHook={passkeyHook} onRegisterPasskey={handleRegisterPasskey} isAdmin={isAdmin} />

      <DeleteAccountSection onAccountDeleted={handleAccountDeleted} userEmail={account?.email} />

      <EditProfileDialog
        profileHook={profileHook}
        updating={updating}
        onSave={() => {
          void handleSaveProfile();
        }}
      />

      <ChangeEmailDialog
        emailHook={emailHook}
        currentEmail={account?.email}
        onRequestUpdate={() => {
          void handleRequestEmailUpdate();
        }}
        onConfirmUpdate={() => {
          void handleConfirmEmailUpdate();
        }}
      />
    </Box>
  );
};
