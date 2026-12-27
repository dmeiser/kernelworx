/**
 * Hook that initializes all the queries for CreateCampaignPage
 */
import { useCallback, useEffect, useState } from 'react';
import { useApolloClient } from '@apollo/client/react';
import { useNavigate } from 'react-router-dom';
import { fetchAllMyProfiles, type MyProfile } from '../lib/myProfiles';
import { useCreateCampaignFormState } from './useCreateCampaignFormState';
import { useCatalogsData } from './useCatalogsData';
import { useProfileEffects } from './useProfileEffects';
import { useProfileRefetch } from './useProfileRefetch';
import { useCreateCampaignSubmitHandler } from './useCreateCampaignSubmitHandler';

export const useCreateCampaignPageSetup = () => {
  const navigate = useNavigate();
  const apolloClient = useApolloClient();
  const formState = useCreateCampaignFormState();

  // listMyProfiles is server-side paginated (capped pages, #328), so walk all
  // nextToken pages instead of relying on a single query response.
  const [profiles, setProfiles] = useState<MyProfile[]>([]);
  const [profilesLoading, setProfilesLoading] = useState(true);

  const loadProfiles = useCallback(async () => {
    setProfilesLoading(true);
    try {
      setProfiles(await fetchAllMyProfiles(apolloClient));
    } catch {
      // Keep whatever list we have; the profile Select shows its empty state.
    } finally {
      setProfilesLoading(false);
    }
  }, [apolloClient]);

  useEffect(() => {
    void loadProfiles();
  }, [loadProfiles]);

  // Use custom hooks for catalogs
  const { filteredPublicCatalogs, filteredMyCatalogs, catalogsLoading } = useCatalogsData();

  // Profile effects (auto-select when the user has exactly one profile)
  useProfileEffects(formState.profileId, formState.setProfileId, profiles, profilesLoading);

  // Profile refetch effect (fires when returning from profile creation)
  const handleProfileRefetch = useCallback(() => {
    void loadProfiles();
  }, [loadProfiles]);
  useProfileRefetch(handleProfileRefetch);

  // Submit handler
  const { handleSubmit, isFormValid } = useCreateCampaignSubmitHandler(formState);

  return {
    formState,
    profiles,
    profilesLoading,
    filteredPublicCatalogs,
    filteredMyCatalogs,
    catalogsLoading,
    handleSubmit,
    isFormValid,
    navigate,
  };
};
