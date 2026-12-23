import { useCallback } from 'react';
import { useMutation } from '@apollo/client/react';
import { useNavigate } from 'react-router-dom';
import { CREATE_CAMPAIGN, LIST_MY_PROFILES, LIST_CAMPAIGNS_BY_PROFILE } from '../lib/graphql';
import { dateToISO } from '../lib/date-utils';
import { ensureProfileId, ensureCatalogId, toUrlId } from '../lib/ids';

export interface CreateCampaignInput {
  profileId: string;
  sharedCampaignCode?: string;
  campaignName?: string;
  campaignYear?: number;
  catalogId?: string | null;
  unitType?: string;
  unitNumber?: number;
  city?: string;
  state?: string;
  startDate?: string;
  endDate?: string;
  shareWithCreator?: boolean;
  idempotencyKey?: string;
  unitCampaignJoinCode?: string;
  unitCampaignJoinId?: string;
}

interface SubmitHandlerParams {
  profileId: string;
  campaignName: string;
  campaignYear: number;
  catalogId: string;
  unitType: string;
  unitNumber: string;
  city: string;
  state: string;
  startDate: string;
  endDate: string;
  isSharedCampaignMode: boolean;
  effectiveSharedCampaignCode: string | undefined;
  shareWithCreator: boolean;
  sharedCampaignCreatedByName: string | undefined;
  onSuccess: (message: string) => void;
  onError: (message: string) => void;
}

export interface ManualCampaignFieldsInput {
  campaignName: string;
  campaignYear: number;
  catalogId: string;
  unitType: string;
  unitNumber: string;
  city: string;
  state: string;
}

/**
 * The manual-mode campaign fields shared by CreateCampaignPage and the Unit
 * Campaign join flow's create-and-join step: catalog/name/year plus unit details
 * when all four unit fields are present.
 */
export const buildManualCampaignFields = ({
  campaignName,
  campaignYear,
  catalogId,
  unitType,
  unitNumber,
  city,
  state,
}: ManualCampaignFieldsInput): Omit<CreateCampaignInput, 'profileId'> => {
  const input: Omit<CreateCampaignInput, 'profileId'> = {
    campaignName,
    campaignYear,
    catalogId: ensureCatalogId(catalogId),
  };
  if (unitType && unitNumber && city && state) {
    input.unitType = unitType;
    input.unitNumber = parseInt(unitNumber, 10);
    input.city = city;
    input.state = state;
  }
  return input;
};

export const useCreateCampaignSubmit = () => {
  const navigate = useNavigate();
  const [createCampaign] = useMutation<{
    createCampaign: {
      campaignId: string;
      campaignName: string;
      campaignYear: number;
    };
  }>(CREATE_CAMPAIGN, {
    refetchQueries: [{ query: LIST_MY_PROFILES }],
  });

  const buildManualInput = (
    base: CreateCampaignInput,
    campaignName: string,
    campaignYear: number,
    catalogId: string,
    unitType: string,
    unitNumber: string,
    city: string,
    state: string,
  ): CreateCampaignInput => ({
    ...base,
    ...buildManualCampaignFields({ campaignName, campaignYear, catalogId, unitType, unitNumber, city, state }),
  });

  const buildSharedInput = (
    base: CreateCampaignInput,
    effectiveSharedCampaignCode: string | undefined,
    shareWithCreator: boolean,
  ): CreateCampaignInput => {
    if (!effectiveSharedCampaignCode) return base;
    return {
      ...base,
      sharedCampaignCode: effectiveSharedCampaignCode,
      shareWithCreator,
    };
  };

  const buildCreateInput = useCallback(
    (
      profileId: string,
      campaignName: string,
      campaignYear: number,
      catalogId: string,
      unitType: string,
      unitNumber: string,
      city: string,
      state: string,
      startDate: string,
      endDate: string,
      isSharedCampaignMode: boolean,
      effectiveSharedCampaignCode: string | undefined,
      shareWithCreator: boolean,
    ): CreateCampaignInput => {
      const base: CreateCampaignInput = {
        profileId,
        startDate: startDate ? dateToISO(startDate) : undefined,
        endDate: endDate ? dateToISO(endDate) : undefined,
      };

      return isSharedCampaignMode
        ? buildSharedInput(base, effectiveSharedCampaignCode, shareWithCreator)
        : buildManualInput(base, campaignName, campaignYear, catalogId, unitType, unitNumber, city, state);
    },
    [],
  );

  const handleSubmit = useCallback(
    async (params: SubmitHandlerParams): Promise<void> => {
      const {
        profileId,
        campaignName,
        campaignYear,
        catalogId,
        unitType,
        unitNumber,
        city,
        state,
        startDate,
        endDate,
        isSharedCampaignMode,
        effectiveSharedCampaignCode,
        shareWithCreator,
        sharedCampaignCreatedByName,
        onSuccess,
        onError,
      } = params;

      const getSuccessMessage = () => {
        if (isSharedCampaignMode && shareWithCreator && sharedCampaignCreatedByName) {
          return `Campaign created and shared with ${sharedCampaignCreatedByName}!`;
        }
        return 'Campaign created successfully!';
      };

      const refetchQueries = [
        { query: LIST_MY_PROFILES },
        {
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: ensureProfileId(profileId) },
        },
      ];

      try {
        const input = buildCreateInput(
          profileId,
          campaignName,
          campaignYear,
          catalogId,
          unitType,
          unitNumber,
          city,
          state,
          startDate,
          endDate,
          isSharedCampaignMode,
          effectiveSharedCampaignCode,
          shareWithCreator,
        );

        const { data } = await createCampaign({
          variables: { input },
          refetchQueries,
        });

        const createdCampaign = data?.createCampaign;
        if (createdCampaign) {
          onSuccess(getSuccessMessage());
          void navigate(`/scouts/${toUrlId(profileId)}/campaigns/${toUrlId(createdCampaign.campaignId)}`);
        }
      } catch (error) {
        if (import.meta.env.DEV) {
          console.error('Failed to create campaign:', error);
        }
        onError('Failed to create campaign. Please try again.');
      }
    },
    [createCampaign, navigate, buildCreateInput],
  );

  return { handleSubmit };
};
