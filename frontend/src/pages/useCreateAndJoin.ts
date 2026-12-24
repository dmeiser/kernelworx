import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery } from '@apollo/client/react';
import { CREATE_CAMPAIGN, GET_UNIT_CAMPAIGN_JOIN_CONTEXT, JOIN_UNIT_CAMPAIGN } from '../lib/graphql';
import { ensureProfileId } from '../lib/ids';
import { createWriteIntent, newIdempotencyKey, notifyScoutCampaignJoinsChanged, refreshQuery } from '../lib/units';
import type { GqlGetUnitCampaignJoinContextQuery, GqlJoinUnitCampaignMutation } from '../types/graphql-generated';

import { attemptJoin, buildCreateInput, createNewCampaign, draftValidationMessage, readMembership, readMutationError } from './unitCampaignJoinModel';
import type { JoinContext, JoinedNotice, NewCampaignDraft } from './unitCampaignJoinModel';

export function useJoinContextDraft(
  joinCode: string,
  profileId: string,
  enabled: boolean,
  onResolved: (context: JoinContext) => void,
) {
  const { data, loading, error, refetch } = useQuery<GqlGetUnitCampaignJoinContextQuery>(GET_UNIT_CAMPAIGN_JOIN_CONTEXT, {
    variables: { joinCode, profileId: ensureProfileId(profileId) },
    skip: !enabled,
    fetchPolicy: 'network-only',
  });
  const context = enabled ? data?.unitCampaignJoinContext ?? null : null;
  useEffect(() => {
    if (context) onResolved(context);
  }, [context, onResolved]);
  return { context, loading: enabled && loading, error, retry: () => void refetch() };
}

export function useCreateAndJoin({
  campaignName,
  profileId,
  listedCampaignId,
  draft,
  validateDraft,
  joinCode,
  unitCampaignJoinId,
  onJoined,
  onProfileUsed,
}: {
  campaignName: string;
  profileId: string;
  listedCampaignId: string | null;
  draft: NewCampaignDraft;
  validateDraft: () => string | null;
  joinCode: string;
  unitCampaignJoinId: string;
  onJoined: (notice: JoinedNotice) => void;
  onProfileUsed: () => Promise<unknown>;
}) {
  const [error, setError] = useState<string | null>(null);
  // Remember a created campaign per profile so retrying a failed join reuses it before refetch lands.
  const [createdByProfile, setCreatedByProfile] = useState<Record<string, string>>({});
  // One WriteIntent per profile so switching profiles mid-retry still replays the original write.
  const createIntents = useRef(new Map<string, ReturnType<typeof createWriteIntent>>());
  const joinKeysByBody = useRef(new Map<string, string>());
  const [joinCampaign, { loading: joining }] = useMutation<GqlJoinUnitCampaignMutation>(JOIN_UNIT_CAMPAIGN, {
    refetchQueries: ['ListScoutCampaignJoins'],
    onCompleted: notifyScoutCampaignJoinsChanged,
  });
  const [createCampaign, { loading: creating }] = useMutation<{ createCampaign: { campaignId: string } }>(CREATE_CAMPAIGN);

  const existingCampaignId = listedCampaignId ?? createdByProfile[profileId] ?? null;

  const createAndRemember = async (): Promise<string> => {
    const intent = createIntents.current.get(profileId) ?? createWriteIntent();
    createIntents.current.set(profileId, intent);
    const body = buildCreateInput(profileId, draft, '', joinCode, unitCampaignJoinId);
    const input = { ...body, idempotencyKey: intent.keyFor(body) };
    const campaignId = await createNewCampaign(createCampaign, input);
    intent.reset();
    setCreatedByProfile((previous) => ({ ...previous, [profileId]: campaignId }));
    return campaignId;
  };

  const join = async () => {
    const validationMessage = existingCampaignId ? null : draftValidationMessage(draft, validateDraft);
    if (validationMessage) {
      setError(validationMessage);
      return;
    }
    setError(null);
    const progress: { step: 'create' | 'join' } = { step: 'create' };
    try {
      await attemptJoin(existingCampaignId, createAndRemember, progress, async (campaignId) => {
        const joinBody = { joinCode, campaignId };
        const joinScope = JSON.stringify(joinBody);
        const key = joinKeysByBody.current.get(joinScope) ?? newIdempotencyKey();
        joinKeysByBody.current.set(joinScope, key);
        const result = await joinCampaign({ variables: { input: { ...joinBody, idempotency: { idempotencyKey: key } } } });
        joinKeysByBody.current.delete(joinScope);
        onJoined({ campaignName, ...readMembership(result) });
        await refreshQuery(onProfileUsed);
      });
    } catch (mutationError) {
      const fallback = progress.step === 'create' ? 'Could not create the campaign.' : 'You could not join this campaign.';
      setError(readMutationError(mutationError, fallback));
      await refreshQuery(onProfileUsed);
    }
  };

  return { error, joining, creating, existingCampaignId, clearError: () => setError(null), join };
}
