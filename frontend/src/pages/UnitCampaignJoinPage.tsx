import React, { useState } from 'react';
import { useLazyQuery, useQuery } from '@apollo/client/react';
import HowToRegIcon from '@mui/icons-material/HowToReg';
import { GET_UNIT_CAMPAIGN_JOIN_INFO, LIST_MY_PROFILES, LIST_MY_SHARES } from '../lib/graphql';
import { PageHeader } from '../components/PageHeader';
import { useCompleteMyProfiles } from '../hooks/useCompleteMyProfiles';
import type { GqlGetUnitCampaignJoinInfoQuery, GqlListMyProfilesQuery, GqlListMySharesQuery } from '../types/graphql-generated';

import { readLookupError, readPreview } from './unitCampaignJoinModel';
import type { JoinedNotice } from './unitCampaignJoinModel';
import { JoinLookupCard, JoinPreviewCard, JoinedNoticeAlert } from './JoinLookupPanels';
import { JoinProfileSection } from './JoinProfilePanel';

export const UnitCampaignJoinPage: React.FC = () => {
  const [code, setCode] = useState('');
  const [lookedUpCode, setLookedUpCode] = useState('');
  const [localMessage, setLocalMessage] = useState<string | null>(null);
  const [joined, setJoined] = useState<JoinedNotice | null>(null);

  const [lookupJoinInfo, lookup] = useLazyQuery<GqlGetUnitCampaignJoinInfoQuery>(GET_UNIT_CAMPAIGN_JOIN_INFO);
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, { variables: { limit: 100 } });
  const allProfiles = useCompleteMyProfiles(profiles.data);
  // A profile shared with WRITE joins on the holder's behalf, so the picker's list is
  // both sources; a failed shares read simply leaves the owned profiles.
  const shares = useQuery<GqlListMySharesQuery>(LIST_MY_SHARES);
  const preview = readPreview(lookup.data);

  const handleLookup = () => {
    const joinCode = code.trim();
    if (!joinCode) {
      setLocalMessage('Enter the join code your Unit admin gave you.');
      return;
    }
    setLocalMessage(null);
    setJoined(null);
    setLookedUpCode(joinCode);
    void lookupJoinInfo({ variables: { joinCode } });
  };

  return (
    <>
      <PageHeader
        title="Join a Unit Campaign"
        subtitle="Your Unit admin runs a campaign under a join code. Enter it here with the Scout profile to enrol."
        icon={HowToRegIcon}
      />

      <JoinLookupCard
        code={code}
        onCodeChange={setCode}
        onLookup={handleLookup}
        loading={lookup.loading}
        localMessage={localMessage}
        serverError={readLookupError(lookup.error)}
      />

      <JoinPreviewCard preview={preview} />
      {preview && preview.isActive && (
        <JoinProfileSection
          preview={preview}
          joined={joined}
          profilesQuery={profiles}
          allProfiles={allProfiles}
          shares={shares.data?.listMyShares}
          joinCode={lookedUpCode}
          onJoined={setJoined}
          onProfileUsed={() => Promise.all([allProfiles.refresh(profiles.refetch), shares.refetch()])}
        />
      )}
      <JoinedNoticeAlert notice={joined} />
    </>
  );
};
