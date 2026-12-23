import React, { useState, useEffect } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { useLazyQuery, useMutation, useApolloClient } from '@apollo/client/react';
import { useNavigate, useLocation } from 'react-router-dom';
import { Typography, Box, Button, Grid, Alert, Stack, Divider, FormControlLabel, Switch } from '@mui/material';
import { Add as AddIcon, CardGiftcard as GiftIcon } from '@mui/icons-material';
import { ProfileCard } from '../components/ProfileCard';
import { CreateProfileDialog } from '../components/CreateProfileDialog';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { PageHeader } from '../components/PageHeader';
import {
  LIST_MY_PROFILES,
  LIST_MY_SHARES,
  CREATE_SELLER_PROFILE,
  GET_MY_ACCOUNT,
  UPDATE_MY_PREFERENCES,
} from '../lib/graphql';
import { fetchAllMyProfiles, type MyProfile } from '../lib/myProfiles';

type Profile = MyProfile;

const DEFAULT_PREFERENCES = { showReadOnlyProfiles: true };

const parsePreferences = (prefs: string | undefined): { showReadOnlyProfiles: boolean } => {
  if (!prefs || prefs === '') {
    return DEFAULT_PREFERENCES;
  }
  try {
    return JSON.parse(prefs);
  } catch {
    return DEFAULT_PREFERENCES;
  }
};

const getPreferencesFromAccount = (
  accountData: { getMyAccount: { accountId: string; preferences?: string } } | undefined,
): { showReadOnlyProfiles: boolean } =>
  accountData?.getMyAccount ? parsePreferences(accountData.getMyAccount.preferences) : DEFAULT_PREFERENCES;

interface LocationState {
  returnTo?: string;
  sharedCampaignCode?: string;
  message?: string;
}

const getLocationState = (state: LocationState | null): LocationState => state || {};

const filterSharedProfiles = (profiles: Profile[], showReadOnlyProfiles: boolean): Profile[] =>
  profiles.filter((profile) => {
    const hasWrite = (profile.permissions ?? []).includes('WRITE');
    return showReadOnlyProfiles || hasWrite;
  });

const areBothProfilesLoaded = (
  myProfilesData: { listMyProfiles: { profiles: Profile[] } } | undefined,
  sharedProfilesLoaded: boolean,
): boolean => myProfilesData !== undefined && sharedProfilesLoaded;

const getMyProfiles = (data: { listMyProfiles: { profiles: Profile[] } } | undefined): Profile[] =>
  data?.listMyProfiles.profiles || [];

const isPageLoading = (profilesLoading: boolean, accountLoading: boolean, bothProfilesLoaded: boolean): boolean =>
  profilesLoading || accountLoading || !bothProfilesLoaded;

const InfoMessageAlert: React.FC<{ message: string }> = ({ message }) => (
  <Alert severity="info" sx={{ mb: 3 }}>
    {message}
  </Alert>
);

const OwnedProfilesSection: React.FC<{ profiles: Profile[] }> = ({ profiles }) =>
  profiles.length > 0 ? (
    <Box mb={4}>
      <Typography variant="h6" gutterBottom>
        Scouts I Own
      </Typography>
      <Grid container spacing={2}>
        {profiles.map((profile) => (
          <Grid key={profile.profileId} size={{ xs: 12, sm: 6, md: 4 }}>
            <ProfileCard
              profileId={profile.profileId}
              sellerName={profile.sellerName}
              isOwner={profile.isOwner ?? false}
              permissions={profile.permissions ?? []}
              latestCampaign={profile.latestCampaign ?? undefined}
            />
          </Grid>
        ))}
      </Grid>
    </Box>
  ) : null;

const SharedProfilesSection: React.FC<{
  profiles: Profile[];
  showDivider: boolean;
}> = ({ profiles, showDivider }) =>
  profiles.length > 0 ? (
    <Box>
      {showDivider && <Divider sx={{ my: 4 }} />}
      <Typography variant="h6" gutterBottom>
        Scouts Shared With Me
      </Typography>
      <Grid container spacing={2}>
        {profiles.map((profile) => (
          <Grid key={profile.profileId} size={{ xs: 12, sm: 6, md: 4 }}>
            <ProfileCard
              profileId={profile.profileId}
              sellerName={profile.sellerName}
              isOwner={profile.isOwner ?? false}
              permissions={profile.permissions ?? []}
              latestCampaign={profile.latestCampaign ?? undefined}
            />
          </Grid>
        ))}
      </Grid>
    </Box>
  ) : null;

const shouldShowEmptyState = (myProfiles: Profile[], filteredSharedProfiles: Profile[], loading: boolean): boolean =>
  myProfiles.length === 0 && filteredSharedProfiles.length === 0 && !loading;

const buildPreferencesVariables = (preferences: { showReadOnlyProfiles: boolean }, newChecked: boolean) => ({
  preferences: JSON.stringify({
    ...preferences,
    showReadOnlyProfiles: newChecked,
  }),
});

const readLivePreferences = (
  apolloClient: ReturnType<typeof useApolloClient>,
  fallback: { showReadOnlyProfiles: boolean },
): { showReadOnlyProfiles: boolean } => {
  try {
    const data = apolloClient.readQuery<{ getMyAccount?: { preferences?: string } }>({
      query: GET_MY_ACCOUNT,
    });
    if (data?.getMyAccount) {
      return parsePreferences(data.getMyAccount.preferences);
    }
  } catch {
    // intentionally ignored
  }
  return fallback;
};

const shouldAutoOpenDialog = (returnPath: string | undefined, createDialogOpen: boolean): boolean =>
  Boolean(returnPath && !createDialogOpen);

const maybeOpenDialog = (shouldOpen: boolean, setCreateDialogOpen: (v: boolean) => void): void => {
  if (shouldOpen) {
    setCreateDialogOpen(true);
  }
};

const getInitialPreferenceValue = (preferences: { showReadOnlyProfiles: boolean }): boolean =>
  preferences.showReadOnlyProfiles ?? true;

const shouldTriggerQueries = (authLoading: boolean, isAuthenticated: boolean, queriesTriggered: boolean): boolean =>
  !authLoading && isAuthenticated && !queriesTriggered;

const maybeTriggerQueries = (
  shouldTrigger: boolean,
  queriesTriggeredRef: React.MutableRefObject<boolean>,
  loadAccount: () => Promise<unknown>,
  loadMyProfiles: () => Promise<unknown>,
  loadSharedProfiles: () => Promise<unknown>,
): void => {
  if (shouldTrigger) {
    queriesTriggeredRef.current = true;
    void loadAccount();
    void loadMyProfiles();
    void loadSharedProfiles();
  }
};

const handleReturnNavigation = (
  returnPath: string | undefined,
  navigate: (path: string, options?: object) => void,
): void => {
  if (returnPath) {
    // profileId-index GSI is eventually consistent.
    setTimeout(() => {
      void navigate(returnPath, {
        replace: true,
        state: { fromProfileCreation: true },
      });
    }, 1500);
  }
};

const updatePreferencesWithRollback = async (
  updatePreferences: (options: { variables: { preferences: string } }) => Promise<unknown>,
  preferences: { showReadOnlyProfiles: boolean },
  checked: boolean,
  setShowReadOnlyProfiles: (v: boolean) => void,
): Promise<void> => {
  setShowReadOnlyProfiles(checked);
  try {
    await updatePreferences({
      variables: buildPreferencesVariables(preferences, checked),
    });
  } catch (error) {
    if (import.meta.env.DEV) {
      console.error('Failed to update preferences:', error);
    }
    setShowReadOnlyProfiles(!checked);
  }
};

const loadSharedProfilesWithErrorHandling = async (
  apolloClient: ReturnType<typeof useApolloClient>,
  query: Parameters<typeof apolloClient.query>[0]['query'],
  setSharedProfiles: (profiles: Profile[]) => void,
  setSharedProfilesLoaded: (loaded: boolean) => void,
  setSharedProfilesError: (error: Error | null) => void,
  setSharedProfilesLoading: (loading: boolean) => void,
): Promise<void> => {
  setSharedProfilesLoading(true);
  setSharedProfilesError(null);
  try {
    const result = await apolloClient.query<{ listMyShares: Profile[] }>({
      query,
      fetchPolicy: 'network-only',
    });
    if (result.error) throw result.error;
    const profiles = getSharedProfilesFromResult(result);
    setSharedProfiles(profiles);
    setSharedProfilesLoaded(true);
  } catch (err) {
    if (import.meta.env.DEV) {
      console.error('Failed to load shared profiles:', err);
    }
    setSharedProfilesError(handleSharedProfilesError(err));
  } finally {
    setSharedProfilesLoading(false);
  }
};

const handleSharedProfilesError = (err: unknown): Error =>
  err instanceof Error ? err : new Error('Failed to load shared profiles');

const getSharedProfilesFromResult = (result: { data?: { listMyShares: Profile[] } }): Profile[] =>
  result.data?.listMyShares || [];

const combineLoadingStates = (loading1: boolean, loading2: boolean): boolean => loading1 || loading2;

const combineErrors = (error1: Error | null | undefined, error2: Error | null): Error | null =>
  (error1 || error2) ?? null;

const ConditionalErrorAlert: React.FC<{ error: Error | null }> = ({ error }) =>
  error ? <ErrorAlert message={`Failed to load profiles: ${error.message}`} /> : null;

const ConditionalInfoAlert: React.FC<{ message: string | undefined }> = ({ message }) =>
  message ? <InfoMessageAlert message={message} /> : null;

const ConditionalEmptyState: React.FC<{
  myProfiles: Profile[];
  filteredSharedProfiles: Profile[];
  loading: boolean;
}> = ({ myProfiles, filteredSharedProfiles, loading }) =>
  shouldShowEmptyState(myProfiles, filteredSharedProfiles, loading) ? (
    <EmptyState title="No Scouts Yet" message='Click "Create Scout" to add your first seller profile.' />
  ) : null;

export const ScoutsPage: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const { isAuthenticated, loading: authLoading } = useAuth();
  const [createDialogOpen, setCreateDialogOpen] = useState(false);

  const locationState = getLocationState(location.state as LocationState | null);
  const returnPath = locationState.returnTo;
  const infoMessage = locationState.message;

  React.useEffect(() => {
    const shouldOpen = shouldAutoOpenDialog(returnPath, createDialogOpen);
    maybeOpenDialog(shouldOpen, setCreateDialogOpen);
  }, [returnPath, createDialogOpen]);

  const [loadAccount, { data: accountData, loading: accountLoading }] = useLazyQuery<{
    getMyAccount: { accountId: string; preferences?: string };
  }>(GET_MY_ACCOUNT, {
    fetchPolicy: 'cache-first',
  });

  const preferences = React.useMemo(() => getPreferencesFromAccount(accountData), [accountData]);

  const [showReadOnlyProfiles, setShowReadOnlyProfiles] = useState(true);

  useEffect(() => {
    setShowReadOnlyProfiles(getInitialPreferenceValue(preferences));
  }, [preferences]);

  const [updatePreferences] = useMutation(UPDATE_MY_PREFERENCES);

  const apolloClient = useApolloClient();

  const handleToggleReadOnly = async (checked: boolean) => {
    const livePreferences = readLivePreferences(apolloClient, preferences);
    await updatePreferencesWithRollback(updatePreferences, livePreferences, checked, setShowReadOnlyProfiles);
  };

  const [myProfiles, setMyProfiles] = useState<Profile[]>([]);
  const [myProfilesLoaded, setMyProfilesLoaded] = useState(false);
  const [myProfilesLoading, setMyProfilesLoading] = useState(false);
  const [myProfilesError, setMyProfilesError] = useState<Error | null>(null);

  const loadMyProfiles = React.useCallback(async () => {
    setMyProfilesLoading(true);
    try {
      setMyProfiles(await fetchAllMyProfiles(apolloClient));
      setMyProfilesLoaded(true);
      setMyProfilesError(null);
    } catch (err) {
      setMyProfilesLoaded(true);
      setMyProfilesError(err as Error);
    } finally {
      setMyProfilesLoading(false);
    }
  }, [apolloClient]);

  const [sharedProfiles, setSharedProfiles] = useState<Profile[]>([]);
  const [sharedProfilesLoading, setSharedProfilesLoading] = useState(false);
  const [sharedProfilesError, setSharedProfilesError] = useState<Error | null>(null);
  const [sharedProfilesLoaded, setSharedProfilesLoaded] = useState(false);

  const loadSharedProfiles = React.useCallback(async () => {
    await loadSharedProfilesWithErrorHandling(
      apolloClient,
      LIST_MY_SHARES,
      setSharedProfiles,
      setSharedProfilesLoaded,
      setSharedProfilesError,
      setSharedProfilesLoading,
    );
  }, [apolloClient]);

  const queriesTriggeredRef = React.useRef(false);

  useEffect(() => {
    const shouldTrigger = shouldTriggerQueries(authLoading, isAuthenticated, queriesTriggeredRef.current);
    maybeTriggerQueries(shouldTrigger, queriesTriggeredRef, loadAccount, loadMyProfiles, loadSharedProfiles);
  }, [authLoading, isAuthenticated, loadAccount, loadMyProfiles, loadSharedProfiles]);

  const [createProfile] = useMutation(CREATE_SELLER_PROFILE, {
    refetchQueries: [{ query: LIST_MY_PROFILES }],
    awaitRefetchQueries: true,
    onCompleted: () => {
      void loadMyProfiles()
        .then(() => {
          handleReturnNavigation(returnPath, (path, opts) => {
            void navigate(path, opts);
          });
        })
        .catch(() => {});
    },
  });

  const handleCreateProfile = async (sellerName: string) => {
    await createProfile({ variables: { sellerName } });
  };

  const myProfilesData = myProfilesLoaded ? { listMyProfiles: { profiles: myProfiles } } : undefined;
  const filteredSharedProfiles = filterSharedProfiles(sharedProfiles, showReadOnlyProfiles);
  const profilesLoading = combineLoadingStates(myProfilesLoading, sharedProfilesLoading);
  const bothProfilesLoaded = areBothProfilesLoaded(myProfilesData, sharedProfilesLoaded);
  const pageLoading = isPageLoading(profilesLoading, accountLoading, bothProfilesLoaded);
  const error = combineErrors(myProfilesError, sharedProfilesError);

  if (pageLoading) {
    return <LoadingState />;
  }

  /* v8 ignore start -- JSX return block tested via MockedProvider tests, MUI components have limited testability in jsdom */
  return (
    <Box>
      <PageHeader
        title="My Scouts"
        action={
          <Stack direction={{ xs: 'column', sm: 'row' }} alignItems="center" spacing={2}>
            <FormControlLabel
              control={
                <Switch
                  checked={showReadOnlyProfiles}
                  onChange={(e) => {
                    void handleToggleReadOnly(e.target.checked);
                  }}
                  disabled={!accountData?.getMyAccount}
                  size="small"
                />
              }
              label={
                <Typography variant="body2" color="text.secondary">
                  Show read-only
                </Typography>
              }
            />
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} flexWrap="wrap">
              <Button
                variant="outlined"
                startIcon={<GiftIcon />}
                onClick={() => {
                  void navigate('/accept-invite');
                }}
              >
                Accept Invite
              </Button>
              <Button variant="contained" startIcon={<AddIcon />} onClick={() => setCreateDialogOpen(true)}>
                Create Scout
              </Button>
            </Stack>
          </Stack>
        }
      />

      <ConditionalErrorAlert error={error} />
      <ConditionalInfoAlert message={infoMessage} />

      <OwnedProfilesSection profiles={myProfiles} />

      <SharedProfilesSection profiles={filteredSharedProfiles} showDivider={myProfiles.length > 0} />

      <ConditionalEmptyState
        myProfiles={myProfiles}
        filteredSharedProfiles={filteredSharedProfiles}
        loading={pageLoading}
      />

      <CreateProfileDialog
        open={createDialogOpen}
        onClose={() => setCreateDialogOpen(false)}
        onSubmit={handleCreateProfile}
      />
    </Box>
  );
  /* v8 ignore stop */
};

/* eslint-disable react-refresh/only-export-components -- Helper functions exported for unit testing */
export {
  parsePreferences,
  getPreferencesFromAccount,
  getLocationState,
  filterSharedProfiles,
  areBothProfilesLoaded,
  getMyProfiles,
  isPageLoading,
  shouldShowEmptyState,
  buildPreferencesVariables,
  shouldAutoOpenDialog,
  maybeOpenDialog,
  getInitialPreferenceValue,
  shouldTriggerQueries,
  maybeTriggerQueries,
  handleReturnNavigation,
  updatePreferencesWithRollback,
  loadSharedProfilesWithErrorHandling,
  handleSharedProfilesError,
  getSharedProfilesFromResult,
};
/* eslint-enable react-refresh/only-export-components */
