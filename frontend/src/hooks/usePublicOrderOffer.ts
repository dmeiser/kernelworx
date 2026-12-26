import { useEffect, useState } from 'react';
import { useQuery } from '@apollo/client/react';
import { PUBLIC_GET_ORDER_OFFER } from '../lib/publicOrderGraphQL';
import type { PublicOfferView } from '../components/public/publicOrderTypes';
import type { GqlPublicGetOrderOfferQuery, GqlPublicGetOrderOfferQueryVariables } from '../types/graphql-generated';

interface RetainedOffer {
  linkKey: string;
  offer: PublicOfferView;
}

function retainedOfferFor(retained: RetainedOffer | null, linkKey: string): PublicOfferView | null {
  if (retained && retained.linkKey === linkKey) {
    return retained.offer;
  }
  return null;
}

export function usePublicOrderOffer(campaignId: string, token: string) {
  const { data, loading, error, refetch } = useQuery<GqlPublicGetOrderOfferQuery, GqlPublicGetOrderOfferQueryVariables>(
    PUBLIC_GET_ORDER_OFFER,
    { variables: { campaignId, token }, skip: !campaignId || !token, fetchPolicy: 'no-cache' },
  );

  const freshOffer = (data?.publicGetOrderOffer ?? null) as PublicOfferView | null;
  const [retained, setRetained] = useState<RetainedOffer | null>(null);
  const linkKey = `${campaignId}|${token}`;

  useEffect(() => {
    if (freshOffer) {
      setRetained({ linkKey, offer: freshOffer });
    }
  }, [freshOffer, linkKey]);

  const offer = freshOffer ?? retainedOfferFor(retained, linkKey);

  return { offer, loading, error, refetch };
}
