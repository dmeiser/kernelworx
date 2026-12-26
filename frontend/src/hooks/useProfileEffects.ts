/**
 * Custom hook for profile effects (auto-select the only profile)
 */
import { useEffect } from 'react';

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
) => {
  // Auto-select profile if only one exists
  useEffect(() => {
    if (!profilesLoading && profiles.length === 1 && !profileId) {
      setProfileId(profiles[0].profileId);
    }
  }, [profilesLoading, profiles, profileId, setProfileId]);
};
