/**
 * ScoutOpportunitiesPage - Show & Sell opportunities for one scout campaign.
 *
 * Lists the participant-safe Show & Sell events the campaign can sign up for
 * (optionally including events whose window has closed via
 * "Include past Show & Sells"), renders each event's slots with capacity, and
 * lets the scout sign up, cancel a signup, or download an .ics calendar file
 * per slot. Sign-ups and cancellations only open inside the backend's
 * self-service window — a SCHEDULED or ACTIVE event whose slot has not
 * started yet (the two gates share one predicate, so nobody is trapped past
 * the start); every mutation carries an idempotency key and refetches the
 * opportunity list.
 */

import React, { useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { useQuery, useMutation } from '@apollo/client/react';
import type { ErrorLike } from '@apollo/client';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  Divider,
  FormControlLabel,
  Stack,
  Switch,
  Typography,
} from '@mui/material';
import { LoadingState } from '../components/LoadingState';
import { ErrorAlert } from '../components/ErrorAlert';
import { EmptyState } from '../components/EmptyState';
import { PageHeader } from '../components/PageHeader';
import { GET_CAMPAIGN } from '../lib/graphql';
import { STATUS_LABELS } from '../lib/showAndSellStatus';
import {
  SCOUT_CAMPAIGN_OPPORTUNITIES,
  SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
  CANCEL_SHOW_AND_SELL_SIGNUP,
} from '../lib/showAndSellGraphql';
import { ensureCampaignId } from '../lib/ids';
import { createIdempotencyKey } from '../lib/idempotency';
import { downloadSignupIcs } from '../lib/buildSignupIcs';
import type { SignupIcsInput } from '../lib/buildSignupIcs';
import type {
  GqlCampaign,
  GqlParticipantSignup,
  GqlShowAndSellOpportunity,
  GqlShowAndSellSlot,
  GqlShowAndSellStatus,
} from '../types';

const NO_OPPORTUNITIES_MESSAGE = 'No Show & Sell opportunities available right now.';

// --- Pure helpers ---

/** Decode the URL campaign param and normalize it to a database-prefixed id. */
function resolveDbCampaignId(encodedCampaignId?: string): string {
  const decoded = encodedCampaignId ? decodeURIComponent(encodedCampaignId) : '';
  return ensureCampaignId(decoded) ?? '';
}

/** Format one instant in the unit's timezone for display. */
function formatInZone(iso: string, timeZone: string): string {
  return new Intl.DateTimeFormat(
    'en-US',
    { timeZone, month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', hourCycle: 'h23' },
  ).format(new Date(iso));
}

/** A "Sep 12, 8:00 AM – Sep 12, 10:30 AM" style range in the unit's timezone. */
function formatTimeRange(startAt: string, endAt: string, timeZone: string): string {
  return `${formatInZone(startAt, timeZone)} – ${formatInZone(endAt, timeZone)}`;
}

/** The caller's own ACTIVE signup for one slot, if any. */
function findActiveSignup(
  opportunity: GqlShowAndSellOpportunity,
  slotId: string,
): GqlParticipantSignup | undefined {
  return opportunity.mySignups.find((signup) => signup.slotId === slotId && signup.status === 'ACTIVE');
}

function isSlotFull(slot: GqlShowAndSellSlot): boolean {
  return slot.activeCount >= slot.capacity;
}

/** The effective statuses that admit a scout's own signup/cancel writes. */
function isSelfServiceStatus(status: GqlShowAndSellStatus): boolean {
  return status === 'SCHEDULED' || status === 'ACTIVE';
}

/** True when the slot's start is still ahead of the given epoch millis. */
function isSlotUpcoming(slot: GqlShowAndSellSlot, nowMs: number): boolean {
  return new Date(slot.startAt).getTime() > nowMs;
}

/** The current epoch millis for the render-time self-service gate. */
function gateNowMs(): number {
  return Date.now();
}

/**
 * The backend's self-service window: the event is SCHEDULED or ACTIVE and
 * the slot has not started yet. Sign-up and cancel share this one predicate,
 * mirroring the handler's single gate, so a scout who could sign up can
 * always cancel while the slot is still ahead.
 */
function canSelfServe(opportunity: GqlShowAndSellOpportunity, slot: GqlShowAndSellSlot, nowMs: number): boolean {
  return isSelfServiceStatus(opportunity.effectiveStatus) && isSlotUpcoming(slot, nowMs);
}

/** Sign-ups open for an upcoming slot with room left, and never mid-mutation. */
function canSignUp(
  opportunity: GqlShowAndSellOpportunity,
  slot: GqlShowAndSellSlot,
  busy: boolean,
  nowMs: number,
): boolean {
  return canSelfServe(opportunity, slot, nowMs) && !isSlotFull(slot) && !busy;
}

function campaignsBackPath(campaign: GqlCampaign): string {
  return `/scouts/${encodeURIComponent(campaign.profileId)}/campaigns/${encodeURIComponent(campaign.campaignId)}`;
}

/** Assemble the .ics payload for one signed-up slot. */
function buildIcsInput(
  opportunity: GqlShowAndSellOpportunity,
  slot: GqlShowAndSellSlot,
  signup: GqlParticipantSignup,
): SignupIcsInput {
  return {
    showAndSellId: opportunity.showAndSellId,
    slotId: slot.slotId,
    profileId: signup.profileId,
    locationName: opportunity.locationName,
    address: opportunity.address,
    unitDisplayName: opportunity.unitDisplayName,
    campaignName: opportunity.campaignName,
    unitTimezone: opportunity.unitTimezone,
    slotLabel: slot.label,
    startAt: slot.startAt,
    endAt: slot.endAt,
  };
}

// --- Data hooks ---

interface OpportunitiesQueryState {
  campaign: GqlCampaign | undefined;
  opportunities: GqlShowAndSellOpportunity[];
  loading: boolean;
  error: ErrorLike | undefined;
}

/** Merge the campaign and opportunities query results into the page state. */
function buildOpportunitiesState(
  campaign: GqlCampaign | undefined,
  rawOpportunities: GqlShowAndSellOpportunity[] | undefined,
  campaignLoading: boolean,
  opportunitiesLoading: boolean,
  campaignError: ErrorLike | undefined,
  opportunitiesError: ErrorLike | undefined,
): OpportunitiesQueryState {
  return {
    campaign,
    opportunities: rawOpportunities ?? [],
    loading: campaignLoading || opportunitiesLoading,
    error: campaignError ?? opportunitiesError,
  };
}

/** Resolve the campaign and its Show & Sell opportunities. */
function useOpportunitiesQueries(dbCampaignId: string, includePast: boolean) {
  const campaignQuery = useQuery<{ getCampaign: GqlCampaign }>(GET_CAMPAIGN, {
    variables: { campaignId: dbCampaignId },
    skip: !dbCampaignId,
  });
  const opportunitiesQuery = useQuery<{ scoutCampaignOpportunities: GqlShowAndSellOpportunity[] }>(
    SCOUT_CAMPAIGN_OPPORTUNITIES,
    {
      variables: { campaignId: dbCampaignId, includePast },
      fetchPolicy: 'network-only',
      skip: !dbCampaignId,
    },
  );
  const state = buildOpportunitiesState(
    campaignQuery.data?.getCampaign,
    opportunitiesQuery.data?.scoutCampaignOpportunities,
    campaignQuery.loading,
    opportunitiesQuery.loading,
    campaignQuery.error,
    opportunitiesQuery.error,
  );
  return { ...state, refetch: opportunitiesQuery.refetch };
}

interface SignupActions {
  signUpForSlot: (
    opportunity: GqlShowAndSellOpportunity,
    slot: GqlShowAndSellSlot,
    profileId: string,
  ) => Promise<void>;
  cancelSignupForSlot: (opportunity: GqlShowAndSellOpportunity, signup: GqlParticipantSignup) => Promise<void>;
  busy: boolean;
  mutationError: string | null;
  dismissMutationError: () => void;
}

/** Signup/cancel mutations with a dismissible error message and a shared busy flag. */
function useSignupActions(dbCampaignId: string, refetch: () => Promise<unknown>): SignupActions {
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [signupSlot, { loading: signupBusy }] = useMutation(SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT, {
    onError: (error) => setMutationError(error.message),
    onCompleted: () => setMutationError(null),
  });
  const [cancelSignup, { loading: cancelBusy }] = useMutation(CANCEL_SHOW_AND_SELL_SIGNUP, {
    onError: (error) => setMutationError(error.message),
    onCompleted: () => setMutationError(null),
  });

  const signUpForSlot = async (
    opportunity: GqlShowAndSellOpportunity,
    slot: GqlShowAndSellSlot,
    profileId: string,
  ) => {
    setMutationError(null);
    try {
      await signupSlot({
        variables: {
          input: {
            showAndSellId: opportunity.showAndSellId,
            slotId: slot.slotId,
            campaignId: dbCampaignId,
            profileId,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
      await refetch();
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the click handler.
    }
  };

  const cancelSignupForSlot = async (opportunity: GqlShowAndSellOpportunity, signup: GqlParticipantSignup) => {
    setMutationError(null);
    try {
      await cancelSignup({
        variables: {
          input: {
            showAndSellId: opportunity.showAndSellId,
            slotId: signup.slotId,
            profileId: signup.profileId,
            expectedVersion: signup.version,
            idempotencyKey: createIdempotencyKey(),
          },
        },
      });
      await refetch();
    } catch {
      // onError already surfaced the message; the catch only keeps the
      // rejected mutate promise from escaping the click handler.
    }
  };

  return {
    signUpForSlot,
    cancelSignupForSlot,
    busy: signupBusy || cancelBusy,
    mutationError,
    dismissMutationError: () => setMutationError(null),
  };
}

// --- Sub-components ---

const OpportunitySummary: React.FC<{ opportunity: GqlShowAndSellOpportunity }> = ({ opportunity }) => (
  <Stack spacing={0.5}>
    <Typography variant="h6">{opportunity.locationName}</Typography>
    {opportunity.address && <Typography color="text.secondary">{opportunity.address}</Typography>}
    <Typography color="text.secondary">{`${opportunity.unitDisplayName} · ${opportunity.unitTimezone}`}</Typography>
    <Typography color="text.secondary">
      {formatTimeRange(opportunity.startAt, opportunity.endAt, opportunity.unitTimezone)}
    </Typography>
    <Chip label={STATUS_LABELS[opportunity.effectiveStatus]} size="small" />
  </Stack>
);

const SlotTimeRow: React.FC<{ slot: GqlShowAndSellSlot; timeZone: string }> = ({ slot, timeZone }) => (
  <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
    {slot.label && <Typography variant="subtitle2" sx={{ fontWeight: 600 }}>{slot.label}</Typography>}
    <Typography color="text.secondary">{formatTimeRange(slot.startAt, slot.endAt, timeZone)}</Typography>
    <Chip label={`${slot.activeCount} / ${slot.capacity}`} size="small" variant="outlined" />
    {isSlotFull(slot) && <Chip label="Full" size="small" color="warning" />}
  </Stack>
);

interface SignedUpActionsProps {
  signup: GqlParticipantSignup;
  showCancel: boolean;
  busy: boolean;
  onDownload: () => void;
  onCancel: () => void;
}

const SignedUpActions: React.FC<SignedUpActionsProps> = ({ signup, showCancel, busy, onDownload, onCancel }) => (
  <Stack direction="row" spacing={1} flexWrap="wrap" alignItems="center">
    <Chip label="Signed Up" size="small" color="success" />
    {signup.actualMinutes > 0 && <Chip label={`Confirmed: ${signup.actualMinutes} min`} size="small" />}
    <Button size="small" onClick={onDownload}>
      Download Calendar (.ics)
    </Button>
    {showCancel && (
      <Button size="small" disabled={busy} onClick={onCancel}>
        Cancel Signup
      </Button>
    )}
  </Stack>
);

interface SlotRowProps {
  slot: GqlShowAndSellSlot;
  opportunity: GqlShowAndSellOpportunity;
  busy: boolean;
  onSignUp: (slot: GqlShowAndSellSlot) => void;
  onCancel: (signup: GqlParticipantSignup) => void;
}

const SlotRow: React.FC<SlotRowProps> = ({ slot, opportunity, busy, onSignUp, onCancel }) => {
  const nowMs = gateNowMs();
  const signup = findActiveSignup(opportunity, slot.slotId);
  const signUpEnabled = canSignUp(opportunity, slot, busy, nowMs);
  const showCancel = canSelfServe(opportunity, slot, nowMs);
  return (
    <Stack spacing={1}>
      <SlotTimeRow slot={slot} timeZone={opportunity.unitTimezone} />
      {signup ? (
        <SignedUpActions
          signup={signup}
          showCancel={showCancel}
          busy={busy}
          onDownload={() => downloadSignupIcs(buildIcsInput(opportunity, slot, signup))}
          onCancel={() => onCancel(signup)}
        />
      ) : (
        <Button variant="outlined" disabled={!signUpEnabled} onClick={() => onSignUp(slot)}>
          Sign Up
        </Button>
      )}
    </Stack>
  );
};

interface OpportunityCardProps {
  opportunity: GqlShowAndSellOpportunity;
  busy: boolean;
  onSignUp: (slot: GqlShowAndSellSlot) => void;
  onCancel: (signup: GqlParticipantSignup) => void;
}

const OpportunityCard: React.FC<OpportunityCardProps> = ({ opportunity, busy, onSignUp, onCancel }) => (
  <Card variant="outlined">
    <CardContent>
      <OpportunitySummary opportunity={opportunity} />
      <Divider sx={{ my: 1 }} />
      <Stack spacing={2}>
        {opportunity.slots.map((slot) => (
          <SlotRow
            key={slot.slotId}
            slot={slot}
            opportunity={opportunity}
            busy={busy}
            onSignUp={onSignUp}
            onCancel={onCancel}
          />
        ))}
      </Stack>
    </CardContent>
  </Card>
);

const IncludePastControl: React.FC<{ includePast: boolean; onToggle: (value: boolean) => void }> = ({
  includePast,
  onToggle,
}) => (
  <FormControlLabel
    control={<Switch checked={includePast} onChange={(event) => onToggle(event.target.checked)} />}
    label="Include past Show & Sells"
  />
);

const NoOpportunitiesState: React.FC = () => <EmptyState message={NO_OPPORTUNITIES_MESSAGE} />;

interface ScoutOpportunitiesContentProps {
  campaign: GqlCampaign;
  opportunities: GqlShowAndSellOpportunity[];
  includePast: boolean;
  error?: ErrorLike;
  onToggleIncludePast: (value: boolean) => void;
  actions: SignupActions;
}

const ScoutOpportunitiesContent: React.FC<ScoutOpportunitiesContentProps> = ({
  campaign,
  opportunities,
  includePast,
  error,
  onToggleIncludePast,
  actions,
}) => {
  const navigate = useNavigate();
  return (
    <Box>
      <PageHeader
        title="Show & Sell Opportunities"
        subtitle={`${campaign.campaignName} ${campaign.campaignYear}`}
        backButton={{
          onClick: () => {
            void navigate(campaignsBackPath(campaign));
          },
          'aria-label': 'Back to campaigns',
        }}
        action={<IncludePastControl includePast={includePast} onToggle={onToggleIncludePast} />}
      />
      {actions.mutationError && (
        <Alert severity="error" onClose={actions.dismissMutationError} sx={{ mb: 2 }}>
          {actions.mutationError}
        </Alert>
      )}
      {error ? (
        <ErrorAlert message={`Failed to load Show & Sell opportunities: ${error.message}`} />
      ) : opportunities.length === 0 ? (
        <NoOpportunitiesState />
      ) : (
        <Stack spacing={2}>
          {opportunities.map((opportunity) => (
            <OpportunityCard
              key={opportunity.showAndSellId}
              opportunity={opportunity}
              busy={actions.busy}
              onSignUp={(slot) => void actions.signUpForSlot(opportunity, slot, campaign.profileId)}
              onCancel={(signup) => void actions.cancelSignupForSlot(opportunity, signup)}
            />
          ))}
        </Stack>
      )}
    </Box>
  );
};

// --- Main component ---

export const ScoutOpportunitiesPage: React.FC = () => {
  const { campaignId: encodedCampaignId } = useParams<{ campaignId?: string }>();
  const dbCampaignId = resolveDbCampaignId(encodedCampaignId);
  const [includePast, setIncludePast] = useState(false);

  const { campaign, opportunities, loading, error, refetch } = useOpportunitiesQueries(dbCampaignId, includePast);
  const actions = useSignupActions(dbCampaignId, refetch);

  // Only the initial load (campaign not resolved yet) replaces the page with a
  // spinner; toggling Include past or refetching keeps the header and controls mounted.
  if (!campaign) {
    if (error) return <ErrorAlert message={`Failed to load Show & Sell opportunities: ${error.message}`} />;
    if (loading) return <LoadingState />;
    return <NoOpportunitiesState />;
  }

  return (
    <ScoutOpportunitiesContent
      campaign={campaign}
      opportunities={opportunities}
      includePast={includePast}
      error={error}
      onToggleIncludePast={setIncludePast}
      actions={actions}
    />
  );
};
