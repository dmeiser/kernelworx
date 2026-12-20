import { useCallback, useEffect, useMemo, useState } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { GET_SHARED_CAMPAIGN } from '../lib/graphql';
import { fetchAllMyProfiles, type MyProfile } from '../lib/myProfiles';
import type { GqlSharedCampaign } from '../types/graphql-generated';

export const useSharedCampaignAndProfiles = (effectiveSharedCampaignCode: string | undefined) => {
  const apolloClient = useApolloClient();
  const {
    data: sharedCampaignData,
    loading: sharedCampaignLoading,
    error: sharedCampaignError,
  } = useQuery<{ getSharedCampaign: GqlSharedCampaign | null }>(GET_SHARED_CAMPAIGN, {
    variables: { sharedCampaignCode: effectiveSharedCampaignCode },
    skip: !effectiveSharedCampaignCode,
  });

  const [profiles, setProfiles] = useState<MyProfile[]>([]);
  const [profilesLoading, setProfilesLoading] = useState(true);
  const [profilesError, setProfilesError] = useState<Error | null>(null);

  const loadProfiles = useCallback(async () => {
    setProfilesLoading(true);
    try {
      setProfiles(await fetchAllMyProfiles(apolloClient));
      setProfilesError(null);
    } catch (err) {
      setProfilesError(err as Error);
    } finally {
      setProfilesLoading(false);
    }
  }, [apolloClient]);

  useEffect(() => {
    void loadProfiles();
  }, [loadProfiles]);

  const refetchProfiles = useCallback(() => loadProfiles(), [loadProfiles]);

  const sharedCampaign = useMemo(() => sharedCampaignData?.getSharedCampaign ?? null, [sharedCampaignData]);

  const isSharedCampaignMode = useMemo(
    () => Boolean(effectiveSharedCampaignCode && sharedCampaign?.isActive && sharedCampaign?.catalog),
    [effectiveSharedCampaignCode, sharedCampaign],
  );

  return {
    sharedCampaign,
    sharedCampaignLoading,
    sharedCampaignError,
    profiles,
    profilesLoading,
    profilesError,
    refetchProfiles,
    isSharedCampaignMode,
  };
};
