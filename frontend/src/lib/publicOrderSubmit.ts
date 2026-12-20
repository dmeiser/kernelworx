import type { GqlPublicCreateOrderInput } from '../types/graphql-generated';
import { addressStarted, MAX_PUBLIC_QUANTITY, type PublicOrderFormState } from './publicOrderValidation';
import type { PublicOfferView } from '../components/public/publicOrderTypes';
import type { PublicOrderSubmittedSummary } from '../components/public/PublicOrderSuccess';

export const BUYER_ACKNOWLEDGEMENTS_ACCEPTED = true;

export function buildPublicOrderInput(args: {
  token: string;
  campaignId: string;
  form: PublicOrderFormState;
}): GqlPublicCreateOrderInput {
  const { token, campaignId, form } = args;
  const input: GqlPublicCreateOrderInput = {
    campaignId,
    token,
    acknowledgementsAccepted: BUYER_ACKNOWLEDGEMENTS_ACCEPTED,
    firstName: form.firstName.trim(),
    lastName: form.lastName.trim(),
    paymentMethod: form.paymentMethod,
    lineItems: submittedLineItems(form.lineItems),
  };

  const phone = form.phone.trim();
  if (phone) input.phone = phone;

  const address = form.address;
  if (addressStarted(address)) {
    input.address = {
      street: address.street.trim(),
      city: address.city.trim(),
      state: address.state.trim(),
      zipCode: address.zipCode.trim(),
    };
  }

  const email = form.email.trim();
  if (email) input.email = email;

  const notes = form.notes.trim();
  if (notes) input.notes = notes;

  return input;
}

export function submittedLineItems(lineItems: Record<string, number>): { productId: string; quantity: number }[] {
  return Object.entries(lineItems)
    .filter(([productId, quantity]) => productId.length > 0 && quantityIsValid(quantity))
    .map(([productId, quantity]) => ({ productId, quantity }));
}

function quantityIsValid(quantity: number): boolean {
  return Number.isInteger(quantity) && quantity > 0 && quantity <= MAX_PUBLIC_QUANTITY;
}

export function buildSubmittedSummary(
  form: PublicOrderFormState,
  offer: PublicOfferView,
  storedPaymentMethod?: string | null,
): PublicOrderSubmittedSummary {
  const productsById = new Map(offer.products.map((product) => [product.productId, product]));
  const lineItems = submittedLineItems(form.lineItems).flatMap((item) => {
    const product = productsById.get(item.productId);
    if (!product) {
      return [];
    }
    return [
      {
        productId: item.productId,
        productName: product.productName,
        quantity: item.quantity,
        pricePerUnit: product.price,
        subtotal: product.price * item.quantity,
      },
    ];
  });

  return {
    firstName: form.firstName.trim(),
    lastName: form.lastName.trim(),
    paymentMethod: storedPaymentMethod?.trim() || form.paymentMethod,
    phone: form.phone.trim() || undefined,
    email: form.email.trim() || undefined,
    lineItems,
  };
}
