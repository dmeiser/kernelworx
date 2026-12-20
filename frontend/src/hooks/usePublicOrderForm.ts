import { useCallback, useMemo, useRef, useState } from 'react';
import { useMutation } from '@apollo/client/react';
import { mapPublicSubmissionErrorMessage } from '../lib/api-utils';
import { PUBLIC_CREATE_ORDER } from '../lib/publicOrderGraphQL';
import type { GqlPublicCreateOrderMutation, GqlPublicCreateOrderMutationVariables } from '../types/graphql-generated';
import { buildPublicOrderInput, buildSubmittedSummary, submittedLineItems } from '../lib/publicOrderSubmit';
import {
  MAX_PUBLIC_QUANTITY,
  validatePublicOrderForm,
  type PublicOrderAddressForm,
  type PublicOrderFieldErrors,
  type PublicOrderFormState,
} from '../lib/publicOrderValidation';
import type { PublicOfferView } from '../components/public/publicOrderTypes';
import type { PublicOrderReceiptView, PublicOrderSubmittedSummary } from '../components/public/PublicOrderSuccess';

const EMPTY_ADDRESS: PublicOrderAddressForm = { street: '', city: '', state: '', zipCode: '' };

export type PublicOrderTextField = 'firstName' | 'lastName' | 'phone' | 'email' | 'paymentMethod' | 'notes';

const emptyForm = (): PublicOrderFormState => ({
  firstName: '',
  lastName: '',
  phone: '',
  email: '',
  address: { ...EMPTY_ADDRESS },
  paymentMethod: '',
  notes: '',
  lineItems: {},
});

function clampQuantity(quantity: number): number {
  if (!Number.isFinite(quantity)) {
    return 0;
  }
  return Math.min(MAX_PUBLIC_QUANTITY, Math.max(0, Math.trunc(quantity)));
}

function outcomeOfSubmission(
  form: PublicOrderFormState,
  offer: PublicOfferView,
  created: GqlPublicCreateOrderMutation['publicCreateOrder'],
): { summary: PublicOrderSubmittedSummary; receipt: PublicOrderReceiptView } {
  const storedPaymentMethod = (created as { paymentMethodName?: string | null }).paymentMethodName;
  return {
    summary: buildSubmittedSummary(form, offer, storedPaymentMethod),
    receipt: {
      orderId: created.orderId,
      receiptUrl: created.receiptUrl,
      totalAmount: created.totalAmount,
      buyerEmailProvided: created.buyerEmailProvided,
      confirmationEmailSent: created.confirmationEmailSent,
    },
  };
}

interface UsePublicOrderFormArgs {
  offer: PublicOfferView;
  token: string;
}

export function usePublicOrderForm({ offer, token }: UsePublicOrderFormArgs) {
  const [form, setForm] = useState<PublicOrderFormState>(emptyForm);
  const [errors, setErrors] = useState<PublicOrderFieldErrors>({});
  const [submitting, setSubmitting] = useState(false);
  const [noEmailPrompt, setNoEmailPrompt] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<PublicOrderReceiptView | null>(null);
  const [summary, setSummary] = useState<PublicOrderSubmittedSummary | null>(null);

  const [mutate] = useMutation<GqlPublicCreateOrderMutation, GqlPublicCreateOrderMutationVariables>(
    PUBLIC_CREATE_ORDER,
  );

  const setField = useCallback(
    (field: PublicOrderTextField, value: string) => setForm((previous) => ({ ...previous, [field]: value })),
    [],
  );

  const setAddressField = useCallback(
    (field: keyof PublicOrderAddressForm, value: string) =>
      setForm((previous) => ({ ...previous, address: { ...previous.address, [field]: value } })),
    [],
  );

  const setQuantity = useCallback((productId: string, quantity: number) => {
    const clamped = clampQuantity(quantity);
    setForm((previous) => ({ ...previous, lineItems: { ...previous.lineItems, [productId]: clamped } }));
  }, []);

  const inFlight = useRef(false);

  const submitNow = async () => {
    if (inFlight.current) {
      return;
    }
    inFlight.current = true;
    setNoEmailPrompt(false);
    setSubmitting(true);
    setSubmitError(null);
    try {
      const result = await mutate({
        variables: { input: buildPublicOrderInput({ token, campaignId: offer.campaignId, form }) },
      });
      const created = result.data?.publicCreateOrder;
      if (created) {
        const outcome = outcomeOfSubmission(form, offer, created);
        setSummary(outcome.summary);
        setReceipt(outcome.receipt);
      }
    } catch (mutationError) {
      setSubmitError(mapPublicSubmissionErrorMessage(mutationError));
    } finally {
      inFlight.current = false;
      setSubmitting(false);
    }
  };

  const submit = async () => {
    const validation = validatePublicOrderForm(form);
    setErrors(validation.errors);
    if (!validation.isValid) return;
    if (!form.email.trim()) {
      setNoEmailPrompt(true);
      return;
    }
    await submitNow();
  };

  const priceById = useMemo(
    () => new Map(offer.products.map((product) => [product.productId, product.price])),
    [offer.products],
  );

  const totalAmount = useMemo(
    () =>
      submittedLineItems(form.lineItems).reduce(
        (total, item) => total + (priceById.get(item.productId) ?? 0) * item.quantity,
        0,
      ),
    [form.lineItems, priceById],
  );

  return {
    form,
    errors,
    submitting,
    noEmailPrompt,
    submitError,
    receipt,
    summary,
    totalAmount,
    setField,
    setAddressField,
    setQuantity,
    setNoEmailPrompt,
    submit,
    submitNow,
  };
}
