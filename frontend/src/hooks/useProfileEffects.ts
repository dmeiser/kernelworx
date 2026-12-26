import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';

interface SellerProfile {
  profileId: string;
  sellerName: string;
  isOwner: boolean;
  permissions?: (string | null)[] | null;
}

export const useProfileEffects = (
  profileId: string,
  setProfileId: (id: string) => void,
  profiles: SellerProfile[],
  profilesLoading: boolean,
  isSharedCampaignMode: boolean,
  effectiveSharedCampaignCode: string | undefined,
  navigate: ReturnType<typeof useNavigate>,
) => {
  useEffect(() => {
    if (!profilesLoading && profiles.length === 1 && !profileId) {
      setProfileId(profiles[0].profileId);
    }
  }, [profilesLoading, profiles, profileId, setProfileId]);

  useEffect(() => {
    if (isSharedCampaignMode && !profilesLoading && profiles.length === 0 && effectiveSharedCampaignCode) {
      void navigate('/scouts', {
        state: {
          returnTo: `/c/${effectiveSharedCampaignCode}`,
          sharedCampaignCode: effectiveSharedCampaignCode,
          message: 'Create a Scout to use this campaign link',
        },
        replace: true,
      });
    }
  }, [isSharedCampaignMode, profilesLoading, profiles.length, effectiveSharedCampaignCode, navigate]);
};
