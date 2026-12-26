/**
 * Custom hook for campaign creation submission
 */
import { useCallback } from 'react';
import { useMutation } from '@apollo/client/react';
import { useNavigate } from 'react-router-dom';
import { CREATE_CAMPAIGN, LIST_MY_PROFILES, LIST_CAMPAIGNS_BY_PROFILE } from '../lib/graphql';
import { dateToISO } from '../lib/date-utils';
import { ensureProfileId, ensureCatalogId, toUrlId } from '../lib/ids';

interface CreateCampaignInput {
  profileId: string;
  campaignName?: string;
  campaignYear?: number;
  catalogId?: string | null;
  unitType?: string;
  unitNumber?: number;
  city?: string;
  state?: string;
  startDate?: string;
  endDate?: string;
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
  onSuccess: (message: string) => void;
  onError: (message: string) => void;
}

// The unit fields are all-or-nothing: they only travel with the mutation when
// every one of the four is present. Kept separate so buildCreateInput stays
// under the complexity ceiling.
const applyUnitFields = (
  input: CreateCampaignInput,
  unitType: string,
  unitNumber: string,
  city: string,
  state: string,
): void => {
  if (unitType && unitNumber && city && state) {
    input.unitType = unitType;
    input.unitNumber = parseInt(unitNumber, 10);
    input.city = city;
    input.state = state;
  }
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
    ): CreateCampaignInput => {
      const input: CreateCampaignInput = {
        profileId,
        campaignName,
        campaignYear,
        catalogId: ensureCatalogId(catalogId),
        startDate: startDate ? dateToISO(startDate) : undefined,
        endDate: endDate ? dateToISO(endDate) : undefined,
      };
      applyUnitFields(input, unitType, unitNumber, city, state);
      return input;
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
        onSuccess,
        onError,
      } = params;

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
        );

        const { data } = await createCampaign({
          variables: { input },
          refetchQueries,
        });

        const createdCampaign = data?.createCampaign;
        if (createdCampaign) {
          onSuccess('Campaign created successfully!');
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
