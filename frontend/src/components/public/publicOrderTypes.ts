import type { GqlPublicGetOrderOfferQuery } from '../../types/graphql-generated';

type GeneratedOffer = GqlPublicGetOrderOfferQuery['publicGetOrderOffer'];

export type PublicProductView = GeneratedOffer['products'][number];

export type PublicPaymentMethodView = GeneratedOffer['paymentMethods'][number];

export interface PublicOfferView extends GeneratedOffer {
  remainingOrders?: number | null;
  isSoldOut?: boolean | null;
}

export function offerHasReachedCap(offer: PublicOfferView): boolean {
  return offer.isSoldOut === true || offer.remainingOrders === 0;
}
