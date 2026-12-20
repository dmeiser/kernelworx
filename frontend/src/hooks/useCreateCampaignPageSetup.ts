import { useCreateCampaignFormState } from './useCreateCampaignFormState';
import { useSharedCampaignAndProfiles } from './useSharedCampaignAndProfiles';
import { useCatalogsData } from './useCatalogsData';
import { useProfileEffects } from './useProfileEffects';
import { useProfileRefetch } from './useProfileRefetch';
import { useSharedCampaignFormInit } from './useSharedCampaignFormInit';
import { useCreateCampaignSubmitHandler } from './useCreateCampaignSubmitHandler';
import { useNavigate } from 'react-router-dom';

export const useCreateCampaignPageSetup = (effectiveSharedCampaignCode: string | undefined) => {
  const navigate = useNavigate();
  const formState = useCreateCampaignFormState();

  const {
    sharedCampaign,
    sharedCampaignLoading,
    sharedCampaignError,
    profiles,
    profilesLoading,
    refetchProfiles,
    isSharedCampaignMode,
  } = useSharedCampaignAndProfiles(effectiveSharedCampaignCode);

  const { filteredPublicCatalogs, filteredMyCatalogs, catalogsLoading } = useCatalogsData(isSharedCampaignMode);

  useProfileEffects(
    formState.profileId,
    formState.setProfileId,
    profiles,
    profilesLoading,
    isSharedCampaignMode,
    effectiveSharedCampaignCode,
    navigate,
  );

  useProfileRefetch(() => {
    void refetchProfiles();
  });

  useSharedCampaignFormInit(
    sharedCampaign,
    formState.setCampaignName,
    formState.setCampaignYear,
    formState.setCatalogId,
    formState.setStartDate,
    formState.setEndDate,
    formState.setUnitType,
    formState.setUnitNumber,
    formState.setCity,
    formState.setState,
  );

  const { handleSubmit, isFormValid } = useCreateCampaignSubmitHandler(formState, isSharedCampaignMode);

  return {
    formState,
    sharedCampaign,
    sharedCampaignLoading,
    sharedCampaignError,
    profiles,
    profilesLoading,
    isSharedCampaignMode,
    filteredPublicCatalogs,
    filteredMyCatalogs,
    catalogsLoading,
    handleSubmit,
    isFormValid,
    navigate,
    effectiveSharedCampaignCode,
  };
};
