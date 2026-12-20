import { useCallback, useEffect, useRef, useState } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import type { ErrorLike } from '@apollo/client';
import {
  GET_MY_PAYMENT_METHODS,
  GET_CAMPAIGN_PUBLIC_ORDER_SETTINGS,
  UPDATE_CAMPAIGN_PUBLIC_ORDER_SETTINGS,
} from '../lib/graphql';
import { isNotFoundError } from '../lib/api-utils';
import { ensureCampaignId } from '../lib/ids';
import type {
  GqlGetCampaignPublicOrderSettingsQuery,
  GqlGetMyPaymentMethodsQuery,
  GqlUpdateCampaignPublicOrderSettingsInput,
  GqlUpdateCampaignPublicOrderSettingsMutation,
} from '../types/graphql-generated';

export const PUBLIC_ORDER_ACK_VERSION = 1;

export type PublicOrderOperation = 'save' | 'rotate' | 'enable' | 'disable';

export interface PublicOrderMutationError {
  operation: PublicOrderOperation;
  message: string;
  error?: unknown;
}

export interface CampaignPublicOrderSettingsState {
  settings: PublicOrderSettingsView | null;
  loading: boolean;
  updating: boolean;
  saved: boolean;
  dirty: boolean;
  draft: PublicOrderSettingsView;
  setField: (field: PublicOrderSettingsField, value: string | boolean | string[] | null) => void;

  availablePaymentMethods: string[];
  save: () => Promise<void>;
  rotateToken: () => Promise<void>;
  disable: () => Promise<void>;
  enable: () => Promise<void>;
  paymentAckAccepted: boolean;
  setPaymentAckAccepted: (value: boolean) => void;
  disclosureAckAccepted: boolean;
  setDisclosureAckAccepted: (value: boolean) => void;
  acknowledgementsAccepted: boolean;
  queryError?: ErrorLike;
  refetch?: () => Promise<unknown>;
  isNotFound?: boolean;
  mutationError: PublicOrderMutationError | null;
  clearMutationError: () => void;
}

export interface PublicOrderSettingsView {
  enabled: boolean;
  token: string | null;
  allowedPaymentMethods: string[];
  acknowledgedAt: string | null;
  ackVersion: number | null;
  publicOrderCount: number;
  campaignId: string;
  campaignName: string;
  campaignState: string;
}

export type PublicOrderSettingsField =
  | 'enabled'
  | 'token'
  | 'allowedPaymentMethods'
  | 'acknowledgedAt'
  | 'ackVersion'
  | 'publicOrderCount'
  | 'campaignId'
  | 'campaignName'
  | 'campaignState';

const emptySettings: PublicOrderSettingsView = {
  enabled: false,
  token: null,
  allowedPaymentMethods: [],
  acknowledgedAt: null,
  ackVersion: null,
  publicOrderCount: 0,
  campaignId: '',
  campaignName: '',
  campaignState: '',
};

const emptyDraft: PublicOrderSettingsView = {
  ...emptySettings,
};

interface UseCampaignPublicOrderSettingsArgs {
  campaignId: string | null;
}

type RawSettings = NonNullable<GqlGetCampaignPublicOrderSettingsQuery['getCampaignPublicOrderSettings']>;
type RawUpdated = NonNullable<GqlUpdateCampaignPublicOrderSettingsMutation['updateCampaignPublicOrderSettings']>;

function hasValidAcknowledgement(
  acknowledgedAt: string | null | undefined,
  ackVersion: number | null | undefined,
): boolean {
  return !!acknowledgedAt && acknowledgedAt !== '' && ackVersion === PUBLIC_ORDER_ACK_VERSION;
}

function mapIdentityFields(raw: {
  enabled: boolean;
  publicOrderCount?: number | null;
  campaignId?: string | null;
  campaignName?: string | null;
  campaignState?: string | null;
}): Pick<PublicOrderSettingsView, 'enabled' | 'publicOrderCount' | 'campaignId' | 'campaignName' | 'campaignState'> {
  return {
    enabled: raw.enabled,
    publicOrderCount: raw.publicOrderCount ?? 0,
    campaignId: raw.campaignId ?? '',
    campaignName: raw.campaignName ?? '',
    campaignState: raw.campaignState ?? '',
  };
}

function mapFetchedToView(fetched: RawSettings): PublicOrderSettingsView {
  return {
    ...mapIdentityFields(fetched),
    token: fetched.shareToken ?? null,
    allowedPaymentMethods: fetched.allowedPaymentMethods ?? [],
    acknowledgedAt: fetched.acknowledgedAt ?? null,
    ackVersion: fetched.ackVersion ?? null,
  };
}

function mapUpdatedToView(updated: RawUpdated): PublicOrderSettingsView {
  return {
    ...mapIdentityFields(updated),
    token: updated.shareToken ?? null,
    allowedPaymentMethods: updated.allowedPaymentMethods ?? [],
    acknowledgedAt: updated.acknowledgedAt ?? null,
    ackVersion: updated.ackVersion ?? null,
  };
}

function buildAvailablePaymentMethods(paymentMethods: { name: string }[]): string[] {
  return Array.from(new Set([...paymentMethods.map((method) => method.name), 'Cash', 'Check']));
}

function extractErrorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

export function useCampaignPublicOrderSettings({
  campaignId,
}: UseCampaignPublicOrderSettingsArgs): CampaignPublicOrderSettingsState {
  const dbCampaignId = campaignId ? ensureCampaignId(campaignId) : null;
  const apolloClient = useApolloClient();
  const [updating, setUpdating] = useState(false);
  const [settings, setSettings] = useState<PublicOrderSettingsView | null>(null);
  const [saved, setSaved] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [draft, setDraft] = useState<PublicOrderSettingsView>(emptyDraft);
  const [paymentAckAccepted, setPaymentAckAccepted] = useState(false);
  const [disclosureAckAccepted, setDisclosureAckAccepted] = useState(false);
  const [availablePaymentMethods, setAvailablePaymentMethods] = useState<string[]>([]);
  const [mutationError, setMutationError] = useState<PublicOrderMutationError | null>(null);

  const acknowledgementsAccepted = paymentAckAccepted && disclosureAckAccepted;

  const clearMutationError = useCallback(() => {
    setMutationError(null);
  }, []);

  const applyAcknowledged = useCallback(
    (acknowledgedAt: string | null | undefined, ackVersion: number | null | undefined) => {
      const accepted = hasValidAcknowledgement(acknowledgedAt, ackVersion);
      setPaymentAckAccepted(accepted);
      setDisclosureAckAccepted(accepted);
    },
    [],
  );

  const {
    data: settingsData,
    loading,
    error: queryError,
    refetch,
  } = useQuery<GqlGetCampaignPublicOrderSettingsQuery>(GET_CAMPAIGN_PUBLIC_ORDER_SETTINGS, {
    variables: { campaignId: dbCampaignId },
    fetchPolicy: 'network-only',
    skip: !dbCampaignId,
    errorPolicy: 'all',
  });

  const { data: paymentMethodsData } = useQuery<GqlGetMyPaymentMethodsQuery>(GET_MY_PAYMENT_METHODS, {
    skip: !dbCampaignId,
  });

  const dirtyRef = useRef(false);
  useEffect(() => {
    dirtyRef.current = dirty;
  }, [dirty]);

  useEffect(() => {
    const fetched = settingsData?.getCampaignPublicOrderSettings;
    if (!fetched) {
      return;
    }
    const mapped = mapFetchedToView(fetched);
    setSettings(mapped);

    if (!dirtyRef.current) {
      setDraft(mapped);
      setSaved(true);
      applyAcknowledged(fetched.acknowledgedAt, fetched.ackVersion);
    }
  }, [settingsData, applyAcknowledged]);

  useEffect(() => {
    const paymentMethods = paymentMethodsData?.myPaymentMethods ?? [];
    setAvailablePaymentMethods(buildAvailablePaymentMethods(paymentMethods));
  }, [paymentMethodsData]);

  const setField = useCallback(
    (field: PublicOrderSettingsField, value: string | boolean | string[] | null) => {
      setDirty(true);
      setDraft((previous) => ({ ...previous, [field]: value }));
    },
    [setDraft, setDirty],
  );

  const applyUpdated = useCallback(
    (updated: RawUpdated) => {
      const mapped = mapUpdatedToView(updated);
      setSettings(mapped);
      setDraft(mapped);
      setSaved(true);
      setDirty(false);
      applyAcknowledged(updated.acknowledgedAt, updated.ackVersion);
    },
    [applyAcknowledged],
  );

  const mutateSettings = async (
    operation: PublicOrderOperation,
    campaignKey: string,
    buildInput: (id: string) => GqlUpdateCampaignPublicOrderSettingsInput,
  ) => {
    setUpdating(true);
    setMutationError(null);
    try {
      const result = await apolloClient.mutate<GqlUpdateCampaignPublicOrderSettingsMutation>({
        mutation: UPDATE_CAMPAIGN_PUBLIC_ORDER_SETTINGS,
        variables: { input: buildInput(campaignKey) },
      });
      if (result.error) {
        throw result.error;
      }
      if (result.data?.updateCampaignPublicOrderSettings) {
        applyUpdated(result.data.updateCampaignPublicOrderSettings);
      }
    } catch (updateError) {
      setMutationError({
        operation,
        message: extractErrorMessage(updateError),
        error: updateError,
      });
    } finally {
      setUpdating(false);
    }
  };

  const save = async () => {
    if (!dbCampaignId) return;
    await mutateSettings(
      'save',
      dbCampaignId,
      (id) =>
        ({
          campaignId: id,
          enabled: draft.enabled,
          allowedPaymentMethods: draft.allowedPaymentMethods,
          acknowledgementsAccepted: acknowledgementsAccepted,
        }) as GqlUpdateCampaignPublicOrderSettingsInput,
    );
  };

  const rotateToken = async () => {
    if (!dbCampaignId) return;
    await mutateSettings(
      'rotate',
      dbCampaignId,
      (id) =>
        ({
          campaignId: id,
          enabled: draft.enabled,
          allowedPaymentMethods: draft.allowedPaymentMethods,
          acknowledgementsAccepted: acknowledgementsAccepted,
          rotateToken: true,
        }) as GqlUpdateCampaignPublicOrderSettingsInput,
    );
  };

  const disable = async () => {
    if (!dbCampaignId) return;
    await mutateSettings(
      'disable',
      dbCampaignId,
      (id) =>
        ({
          campaignId: id,
          enabled: false,
          allowedPaymentMethods: draft.allowedPaymentMethods,
        }) as GqlUpdateCampaignPublicOrderSettingsInput,
    );
  };

  const enable = async () => {
    if (!dbCampaignId) return;
    await mutateSettings(
      'enable',
      dbCampaignId,
      (id) =>
        ({
          campaignId: id,
          enabled: true,
          allowedPaymentMethods: draft.allowedPaymentMethods,
          acknowledgementsAccepted: acknowledgementsAccepted,
        }) as GqlUpdateCampaignPublicOrderSettingsInput,
    );
  };

  return {
    settings,
    loading,
    updating,
    saved,
    dirty,
    draft,
    setField,
    availablePaymentMethods,
    save,
    rotateToken,
    disable,
    enable,
    paymentAckAccepted,
    setPaymentAckAccepted,
    disclosureAckAccepted,
    setDisclosureAckAccepted,
    acknowledgementsAccepted,
    queryError,
    refetch,
    isNotFound: isNotFoundError(queryError),
    mutationError,
    clearMutationError,
  };
}
