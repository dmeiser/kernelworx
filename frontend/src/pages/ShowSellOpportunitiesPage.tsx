import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useApolloClient, useMutation, useQuery } from '@apollo/client/react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { Alert, Box, Button, Card, CardContent, Chip, MenuItem, Stack, TextField, Typography } from '@mui/material';
import FileDownloadIcon from '@mui/icons-material/FileDownload';
import {
  CANCEL_SHOW_AND_SELL_SIGNUP,
  GET_SHOW_AND_SELL_OPPORTUNITY,
  LIST_MY_PROFILES,
  LIST_MY_SCOUT_COMMITMENTS,
  LIST_MY_SHARES_SUMMARY,
  LIST_SCOUT_CAMPAIGN_JOINS,
  LIST_UNIT_CAMPAIGN_OPPORTUNITIES,
  SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT,
} from '../lib/graphql';
import {
  SHOW_AND_SELL_PAGE_SIZE,
  acceptsSignups,
  collidingCommitments,
  describeShowAndSellFailure,
  intervalLabel,
  openPlaces,
  readSignupCalendarData,
  showAndSellStatusLabel,
  signupForSlot,
  slotAvailabilityLabel,
  withIdempotency,
} from '../lib/showSell';
import { isForbiddenError } from '../lib/api-utils';
import { buildInvite, downloadInvite, inviteFileName } from '../lib/reportIcs';
import { ensureProfileId } from '../lib/ids';
import {
  createWriteIntent,
  isIdentityComplete,
  isIdentitySettled,
  readableProfiles,
  refreshQuery,
  scoutReportPath,
} from '../lib/units';
import { ConnectionRestNotice } from '../components/ConnectionRestNotice';
import { EmptyState } from '../components/EmptyState';
import { ErrorAlert, ErrorNote } from '../components/ErrorAlert';
import { LoadingState } from '../components/LoadingState';
import { PageHeader } from '../components/PageHeader';
import { QueryGate } from '../components/QueryGate';
import { useCompleteConnection } from '../hooks/useCompleteConnection';
import { useCompleteScoutCampaignJoins, type ScoutCampaignJoin } from '../hooks/useCompleteScoutCampaignJoins';
import { useCompleteMyProfiles } from '../hooks/useCompleteMyProfiles';
import type {
  GqlGetShowAndSellOpportunityQuery,
  GqlListMyProfilesQuery,
  GqlListMyScoutCommitmentsQuery,
  GqlListMySharesSummaryQuery,
  GqlListScoutCampaignJoinsQuery,
  GqlListUnitCampaignOpportunitiesQuery,
  GqlParticipantCommitmentFieldsFragment,
  GqlParticipantSignupFieldsFragment,
  GqlShowAndSellOpportunityFieldsFragment,
} from '../types/graphql-generated';

type Opportunity = GqlShowAndSellOpportunityFieldsFragment;
type OpportunitySlot = Opportunity['slots'][number];
type Commitment = GqlParticipantCommitmentFieldsFragment;
type Profile = { profileId: string; sellerName?: string | null };

const OPPORTUNITY_VARIABLES = (unitCampaignId: string, includePast: boolean) => ({
  unitCampaignId,
  includePast,
  page: { limit: SHOW_AND_SELL_PAGE_SIZE },
});

const PARTICIPANT_FORBIDDEN_COPY =
  'Only a Unit Admin of this Unit or someone with write access to this Scout profile can make this change.';

function describeOpportunityFailure(error: unknown, fallback: string): string {
  if (isForbiddenError(error)) return PARTICIPANT_FORBIDDEN_COPY;
  return describeShowAndSellFailure(error, fallback);
}

function matchedOption(options: readonly Profile[], requested: string | null): string | null {
  const trimmed = requested?.trim();
  if (!trimmed) return null;
  const normalized = ensureProfileId(trimmed);
  return options.find((option) => ensureProfileId(option.profileId) === normalized)?.profileId ?? null;
}

function chosenOf(options: readonly Profile[], requested: string | null): string {
  return matchedOption(options, requested) ?? options[0]?.profileId ?? '';
}

function scoutCampaignOf(campaigns: readonly ScoutCampaignJoin[], unitCampaignId: string): string | null {
  const joined = campaigns.find((campaign) => campaign.unitCampaignId === unitCampaignId && campaign.isActive);
  return joined?.campaignId ?? null;
}

function timezoneOf(items: readonly Opportunity[]): string {
  return items[0]?.timezone ?? 'UTC';
}

function activeCommitments(commitments: readonly Commitment[]): Commitment[] {
  return commitments.filter((commitment) => commitment.status === 'ACTIVE');
}

function otherActivePlaces(
  commitments: readonly Commitment[],
  showAndSellId: string,
  slotId: string,
): Commitment[] {
  return activeCommitments(commitments).filter(
    (commitment) => !(commitment.showAndSellId === showAndSellId && commitment.slotId === slotId),
  );
}

function identityPending(
  profiles: { loading: boolean; data?: unknown },
  shares: { loading: boolean; data?: unknown },
  allProfiles: { loadingRest: boolean; hasCompletePages: boolean },
): boolean {
  return !isIdentitySettled(profiles, shares) || (allProfiles.loadingRest && !allProfiles.hasCompletePages);
}

function identityFailed(
  profiles: { loading: boolean; error?: unknown; data?: unknown },
  shares: { loading: boolean; error?: unknown; data?: unknown },
  allProfiles: { failedRest: boolean; hasCompletePages: boolean },
): boolean {
  return !isIdentityComplete(profiles, shares) || (allProfiles.failedRest && !allProfiles.hasCompletePages);
}

function joinNoticeFlags(
  joins: { loading: boolean; error?: unknown; data?: unknown },
  allJoins: { loadingRest: boolean; failedRest: boolean },
): { loading: boolean; failed: boolean } {
  return {
    loading: joins.loading || allJoins.loadingRest,
    failed: (Boolean(joins.error) && !joins.data) || allJoins.failedRest,
  };
}

export const ShowSellOpportunitiesPage: React.FC = () => {
  const { unitCampaignId = '' } = useParams();
  const profiles = useQuery<GqlListMyProfilesQuery>(LIST_MY_PROFILES, {});
  const allProfiles = useCompleteMyProfiles(profiles.data);
  const shares = useQuery<GqlListMySharesSummaryQuery>(LIST_MY_SHARES_SUMMARY, {});
  const options = useMemo(
    () => readableProfiles<Profile>(allProfiles.profiles, shares.data?.listMyShares ?? []),
    [allProfiles.profiles, shares.data],
  );
  if (identityPending(profiles, shares, allProfiles)) return <LoadingState />;
  if (identityFailed(profiles, shares, allProfiles))
    return <ErrorAlert message="Your Scout profiles could not be read, so signups cannot be shown yet." />;
  return (
    <>
      {allProfiles.failedRest && (
        <ErrorAlert
          sx={{ mb: 2 }}
          message="Could not refresh all of your Scout profiles, so previously loaded Scouts are shown."
        />
      )}
      <ScoutWorkspace
        options={options}
        unitCampaignId={unitCampaignId}
        ownProfiles={allProfiles.profiles}
        shares={shares}
      />
    </>
  );
};

const ScoutWorkspace: React.FC<{
  options: readonly Profile[];
  unitCampaignId: string;
  ownProfiles: readonly Profile[];
  shares: { data?: GqlListMySharesSummaryQuery };
}> = ({ options, unitCampaignId, ownProfiles, shares }) => {
  const client = useApolloClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const profileId = chosenOf(options, searchParams.get('profile'));
  const onPick = (nextProfileId: string) => {
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set('profile', nextProfileId);
        return next;
      },
      { replace: true },
    );
  };

  const joins = useQuery<GqlListScoutCampaignJoinsQuery>(LIST_SCOUT_CAMPAIGN_JOINS, {
    variables: { profileId },
    skip: profileId === '',
  });
  const allJoins = useCompleteScoutCampaignJoins(joins.data?.listCampaignsByProfile, profileId, SHOW_AND_SELL_PAGE_SIZE);
  const opportunities = useQuery<GqlListUnitCampaignOpportunitiesQuery>(LIST_UNIT_CAMPAIGN_OPPORTUNITIES, {
    variables: OPPORTUNITY_VARIABLES(unitCampaignId, false),
  });
  const allOpportunities = useCompleteConnection<Opportunity>(opportunities.data?.unitCampaignOpportunities, {
    query: LIST_UNIT_CAMPAIGN_OPPORTUNITIES,
    field: 'unitCampaignOpportunities',
    limit: SHOW_AND_SELL_PAGE_SIZE,
    variables: { unitCampaignId, includePast: false },
  });
  const commitments = useQuery<GqlListMyScoutCommitmentsQuery>(LIST_MY_SCOUT_COMMITMENTS, {
    variables: { profileId, includeCancelled: false, page: { limit: SHOW_AND_SELL_PAGE_SIZE } },
    skip: profileId === '',
  });
  const allCommitments = useCompleteConnection<Commitment>(commitments.data?.myScoutCommitments, {
    query: LIST_MY_SCOUT_COMMITMENTS,
    field: 'myScoutCommitments',
    limit: SHOW_AND_SELL_PAGE_SIZE,
    variables: { profileId, includeCancelled: false },
  });

  const scoutCampaignId = useMemo(
    () => scoutCampaignOf(allJoins.campaigns, unitCampaignId),
    [allJoins.campaigns, unitCampaignId],
  );
  const items = allOpportunities.items;

  const [pendingInvite, setPendingInvite] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [scoutViewTokens, setScoutViewTokens] = useState<ReadonlyMap<string, number>>(() => new Map());
  const bumpScoutView = (showAndSellId: string) => {
    setScoutViewTokens((tokens) => {
      const next = new Map(tokens);
      next.set(showAndSellId, (next.get(showAndSellId) ?? 0) + 1);
      return next;
    });
  };
  const intent = React.useRef(createWriteIntent());
  const [signupScout, { loading: signingUp }] = useMutation(SIGNUP_SCOUT_FOR_SHOW_AND_SELL_SLOT);
  const [cancelSignup] = useMutation(CANCEL_SHOW_AND_SELL_SIGNUP);

  const profileCanWrite = canWrite(ownProfiles, shares.data, profileId);
  const canSignup = scoutCampaignId !== null && profileCanWrite;

  const refreshOpportunities = () => allOpportunities.refresh(() => opportunities.refetch());
  const refreshCommitments = () => allCommitments.refresh(() => commitments.refetch());

  const take = async (event: Opportunity, slotId: string) => {
    if (profileId === '' || scoutCampaignId === null || !profileCanWrite) return;
    setError(null);
    const body = { showAndSellId: event.showAndSellId, slotId, campaignId: scoutCampaignId, profileId };
    try {
      await signupScout({ variables: { input: withIdempotency(body, intent.current) } });
      intent.current.reset();
      setNotice('You are signed up for this shift. Download the calendar invite if you want it on your calendar.');
      setPendingInvite(`${event.showAndSellId}:${slotId}`);
    } catch (mutationError) {
      setError(describeOpportunityFailure(mutationError, 'Could not sign up for this shift.'));
      setPendingInvite(null);
    }
    await refreshQuery(refreshOpportunities);
    await refreshQuery(refreshCommitments);
    bumpScoutView(event.showAndSellId);
  };

  const give = async (showAndSellId: string, signup: GqlParticipantSignupFieldsFragment) => {
    if (profileId === '' || !profileCanWrite) return;
    setError(null);
    const body = {
      showAndSellId,
      slotId: signup.slotId,
      profileId,
      version: { expectedVersion: signup.signupVersion },
    };
    try {
      await cancelSignup({ variables: { input: withIdempotency(body, intent.current) } });
      intent.current.reset();
      setNotice('Signup cancelled.');
    } catch (mutationError) {
      setError(describeOpportunityFailure(mutationError, 'Could not cancel signup.'));
    }
    await refreshQuery(refreshOpportunities);
    await refreshQuery(refreshCommitments);
    bumpScoutView(showAndSellId);
  };

  const invite = async (showAndSellId: string, slotId: string) => {
    if (profileId === '' || !profileCanWrite) return;
    setError(null);
    try {
      const data = await readSignupCalendarData(
        client,
        { showAndSellId, slotId, profileId },
        'The server answered no calendar data for this shift.',
      );
      downloadInvite(inviteFileName(data), buildInvite(data));
      setNotice(
        'The invite was downloaded by your browser. It is not stored anywhere, and it will not update itself if the plan changes.',
      );
    } catch (calendarError) {
      setError(describeOpportunityFailure(calendarError, 'Could not read the calendar data for this shift.'));
    }
  };

  return (
    <>
      <PageHeader
        title="Show & Sell signups"
        subtitle="Show & Sell shifts for your Scouts, and their current signups"
      />
      <Box sx={{ mb: 3, display: 'flex', gap: 1.5, alignItems: 'center', flexWrap: 'wrap' }}>
        <ProfilePicker options={options} value={profileId} onPick={onPick} />
        <Button
          component={Link}
          to={scoutReportPath({ unitCampaignId, profileId })}
          variant="outlined"
          disabled={profileId === ''}
          data-testid="scout-report-link"
          sx={{ minHeight: 44 }}
        >
          My Scout report
        </Button>
      </Box>
      <ScoutJoinsNotice
        {...joinNoticeFlags(joins, allJoins)}
        scoutCampaignId={scoutCampaignId}
        profileId={profileId}
      />
      <SignupNotice message={notice} />
      <ErrorNote message={error} />
      <CommitmentPanel
        commitments={activeCommitments(allCommitments.items)}
        timezone={timezoneOf(items)}
        canWrite={profileCanWrite}
        onInvite={(showAndSellId, slotId) => void invite(showAndSellId, slotId)}
      />
      <QueryGate
        query={opportunities}
        loading={<LoadingState minHeight="200px" />}
        failure={<ErrorAlert message="This campaign has no Show & Sell for you, or it is not one you can reach." />}
      >
        <OpportunityList
          items={items}
          profileId={profileId}
          scoutViewTokens={scoutViewTokens}
          canWrite={profileCanWrite}
          canSignup={canSignup}
          signingUp={signingUp}
          pendingInvite={pendingInvite}
          commitments={allCommitments.items}
          onTake={(event, slotId) => void take(event, slotId)}
          onGive={(event, signup) => void give(event.showAndSellId, signup)}
          onInvite={(event, slotId) => void invite(event.showAndSellId, slotId)}
        />
        <ConnectionRestNotice loading={allOpportunities.loadingRest} failed={allOpportunities.failedRest} />
      </QueryGate>
    </>
  );
};

const ProfilePicker: React.FC<{
  options: readonly Profile[];
  value: string;
  onPick: (profileId: string) => void;
}> = ({ options, value, onPick }) => (
  <TextField
    select
    label="Signed up as"
    value={value}
    onChange={(event) => onPick(event.target.value)}
    disabled={options.length === 0}
    data-testid="profile-picker"
    helperText="Your own Scouts and Scouts shared with you. Read-only shares can view shifts and signups, but cannot sign up, cancel signups, or download calendar invites."
    sx={{ minWidth: 320 }}
  >
    {options.map((profile) => (
      <MenuItem key={profile.profileId} value={profile.profileId} data-testid={`profile-option-${profile.profileId}`}>
        {profile.sellerName ?? profile.profileId}
      </MenuItem>
    ))}
  </TextField>
);

const ScoutJoinsNotice: React.FC<{
  failed: boolean;
  loading: boolean;
  scoutCampaignId: string | null;
  profileId: string;
}> = ({ failed, loading, scoutCampaignId, profileId }) => {
  if (failed) {
    return (
      <ErrorAlert message="Could not load all campaigns for this Scout, so signup eligibility could not be checked." />
    );
  }
  if (loading) return null;
  return <RosterNotice joined={scoutCampaignId !== null && profileId !== ''} />;
};

const RosterNotice: React.FC<{ joined: boolean }> = ({ joined }) => {
  if (joined) return null;
  return (
    <Alert severity="info" sx={{ mb: 3 }} data-testid="not-on-roster">
      This Scout is not on this campaign’s roster, so there is nothing to sign up for here. A Scout joins with the
      campaign’s join code.
    </Alert>
  );
};

const SignupNotice: React.FC<{ message: string | null }> = ({ message }) => {
  if (message === null) return null;
  return (
    <Alert severity="success" sx={{ mb: 3 }} data-testid="signup-notice">
      {message}
    </Alert>
  );
};

const OpportunityList: React.FC<{
  items: Opportunity[];
  profileId: string;
  scoutViewTokens: ReadonlyMap<string, number>;
  canWrite: boolean;
  canSignup: boolean;
  signingUp: boolean;
  pendingInvite: string | null;
  commitments: readonly Commitment[];
  onTake: (event: Opportunity, slotId: string) => void;
  onGive: (event: Opportunity, signup: GqlParticipantSignupFieldsFragment) => void;
  onInvite: (event: Opportunity, slotId: string) => void;
}> = ({
  items,
  profileId,
  scoutViewTokens,
  canWrite,
  canSignup,
  signingUp,
  pendingInvite,
  commitments,
  onTake,
  onGive,
  onInvite,
}) => {
  if (items.length === 0) {
    return (
      <EmptyState
        title="No Show & Sell shifts open right now"
        message="When this campaign’s Kernels schedule a Show & Sell and open its slots, the events and shifts appear here."
      />
    );
  }
  return (
    <Stack spacing={2}>
      {items.map((event) => (
        <OpportunityCard
          key={event.showAndSellId}
          event={event}
          profileId={profileId}
          scoutViewToken={scoutViewTokens.get(event.showAndSellId) ?? 0}
          canWrite={canWrite}
          canSignup={canSignup}
          signingUp={signingUp}
          inviteKey={pendingInvite}
          commitments={commitments}
          onTake={(slotId) => onTake(event, slotId)}
          onGive={(signup) => onGive(event, signup)}
          onInvite={(slotId) => onInvite(event, slotId)}
        />
      ))}
    </Stack>
  );
};

const OpportunityCard: React.FC<{
  event: Opportunity;
  profileId: string;
  scoutViewToken: number;
  canWrite: boolean;
  canSignup: boolean;
  signingUp: boolean;
  inviteKey: string | null;
  commitments: readonly Commitment[];
  onTake: (slotId: string) => void;
  onGive: (signup: GqlParticipantSignupFieldsFragment) => void;
  onInvite: (slotId: string) => void;
}> = ({
  event,
  profileId,
  scoutViewToken,
  canWrite,
  canSignup,
  signingUp,
  inviteKey,
  commitments,
  onTake,
  onGive,
  onInvite,
}) => {
  const scoutView = useQuery<GqlGetShowAndSellOpportunityQuery>(GET_SHOW_AND_SELL_OPPORTUNITY, {
    variables: { showAndSellId: event.showAndSellId, profileId },
    skip: profileId === '',
  });
  useScoutViewRefresh(scoutView, scoutViewToken);
  const view = scoutView.data?.showAndSellOpportunity ?? null;
  const shown = view ?? event;
  return (
    <Card variant="outlined" data-testid={`opportunity-${event.showAndSellId}`}>
      <CardContent>
        <Stack spacing={1}>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
            <Typography variant="h6" data-testid={`opportunity-location-${event.showAndSellId}`}>
              {shown.locationName}
            </Typography>
            <Chip
              size="small"
              label={showAndSellStatusLabel(shown.status)}
              data-testid={`opportunity-status-${event.showAndSellId}`}
            />
            <WeOweChip event={shown} />
          </Stack>
          <Typography color="text.secondary" data-testid={`opportunity-when-${event.showAndSellId}`}>
            {intervalLabel(shown.startAt, shown.endAt, shown.timezone)}
          </Typography>
          <OpportunityAddress event={shown} />
          <NoSlotsNote event={shown} />
          <ScoutViewNotice showAndSellId={event.showAndSellId} view={view} loading={scoutView.loading} />
          {shown.slots.map((slot) => (
            <SlotOfferRow
              key={slot.slotId}
              slot={slot}
              event={shown}
              signup={view ? signupForSlot(view.mySignups, slot.slotId) : undefined}
              actionsKnown={view !== null}
              collisions={collidingCommitments(slot, otherActivePlaces(commitments, event.showAndSellId, slot.slotId))}
              canWrite={canWrite}
              canSignup={canSignup}
              signingUp={signingUp}
              inviteRequested={inviteKey === `${event.showAndSellId}:${slot.slotId}`}
              onTake={onTake}
              onGive={onGive}
              onInvite={onInvite}
            />
          ))}
        </Stack>
      </CardContent>
    </Card>
  );
};

function useScoutViewRefresh(scoutView: { refetch: () => unknown }, token: number): void {
  const seen = useRef(token);
  useEffect(() => {
    if (token === seen.current) return;
    seen.current = token;
    void scoutView.refetch();
  }, [scoutView, token]);
}

const ScoutViewNotice: React.FC<{ showAndSellId: string; view: Opportunity | null; loading: boolean }> = ({
  showAndSellId,
  view,
  loading,
}) => {
  if (view !== null) return null;
  if (loading) {
    return (
      <Typography variant="body2" color="text.secondary" data-testid={`scout-view-loading-${showAndSellId}`}>
        Checking which shifts this Scout is signed up for…
      </Typography>
    );
  }
  return (
    <Typography variant="body2" color="text.secondary" data-testid={`scout-view-refused-${showAndSellId}`}>
      This Scout cannot sign up for this Show &amp; Sell, so signup actions are unavailable.
    </Typography>
  );
};

const WeOweChip: React.FC<{ event: Opportunity }> = ({ event }) => {
  if (!event.weOweEnabled) return null;
  return <Chip size="small" variant="outlined" label="We Owe offered" data-testid="opportunity-we-owe" />;
};

const OpportunityAddress: React.FC<{ event: Opportunity }> = ({ event }) => {
  if (!event.address) return null;
  return (
    <Typography color="text.secondary" data-testid="opportunity-address">
      {event.address}
    </Typography>
  );
};

const NoSlotsNote: React.FC<{ event: Opportunity }> = ({ event }) => {
  if (event.slots.length > 0) return null;
  return (
    <Typography color="text.secondary" data-testid="no-slots-offered">
      No working slots have been opened for this event yet.
    </Typography>
  );
};

const SlotOfferRow: React.FC<{
  slot: OpportunitySlot;
  event: Opportunity;
  signup?: GqlParticipantSignupFieldsFragment;
  actionsKnown: boolean;
  collisions: readonly unknown[];
  canWrite: boolean;
  canSignup: boolean;
  signingUp: boolean;
  inviteRequested: boolean;
  onTake: (slotId: string) => void;
  onGive: (signup: GqlParticipantSignupFieldsFragment) => void;
  onInvite: (slotId: string) => void;
}> = ({
  slot,
  event,
  signup,
  actionsKnown,
  collisions,
  canWrite,
  canSignup,
  signingUp,
  inviteRequested,
  onTake,
  onGive,
  onInvite,
}) => {
  const open = acceptsSignups(event.status) && openPlaces(slot) > 0;
  return (
    <Stack
      direction="row"
      spacing={2}
      alignItems="center"
      flexWrap="wrap"
      useFlexGap
      data-testid={`slot-offer-${slot.slotId}`}
    >
      <Box sx={{ flexGrow: 1 }}>
        <Typography data-testid={`slot-offer-label-${slot.slotId}`}>{slot.label || 'Slot'}</Typography>
        <Typography variant="body2" color="text.secondary" data-testid={`slot-when-${slot.slotId}`}>
          {intervalLabel(slot.startAt, slot.endAt, event.timezone)}
        </Typography>
        <Typography variant="body2" color="text.secondary" data-testid={`slot-availability-${slot.slotId}`}>
          {slotAvailabilityLabel(slot, event.status, signup)}
        </Typography>
        <SlotConflictNote slot={slot} collisions={collisions} />
      </Box>
      {slotActions({
        slot,
        event,
        signup,
        actionsKnown,
        open,
        canWrite,
        canSignup,
        signingUp,
        inviteRequested,
        onTake,
        onGive,
        onInvite,
      })}
    </Stack>
  );
};

function slotActions(args: {
  slot: OpportunitySlot;
  event: Opportunity;
  signup?: GqlParticipantSignupFieldsFragment;
  actionsKnown: boolean;
  open: boolean;
  canWrite: boolean;
  canSignup: boolean;
  signingUp: boolean;
  inviteRequested: boolean;
  onTake: (slotId: string) => void;
  onGive: (signup: GqlParticipantSignupFieldsFragment) => void;
  onInvite: (slotId: string) => void;
}): React.ReactNode {
  if (!args.actionsKnown) return null;
  if (args.signup !== undefined && args.signup.status === 'ACTIVE') {
    return (
      <HeldPlaceActions
        slot={args.slot}
        signup={args.signup}
        event={args.event}
        canWrite={args.canWrite}
        onGive={args.onGive}
        onInvite={args.onInvite}
      />
    );
  }
  return (
    <>
      <TakePlaceButton
        slotId={args.slot.slotId}
        blocked={takeBlocked(args.open, args.canSignup, args.signingUp)}
        onTake={args.onTake}
      />
      <NewPlaceInvite
        requested={args.inviteRequested}
        slotId={args.slot.slotId}
        canWrite={args.canWrite}
        onInvite={args.onInvite}
      />
    </>
  );
}

const NewPlaceInvite: React.FC<{
  requested: boolean;
  slotId: string;
  canWrite: boolean;
  onInvite: (slotId: string) => void;
}> = ({ requested, slotId, canWrite, onInvite }) => {
  if (!requested) return null;
  return (
    <Button
      size="small"
      startIcon={<FileDownloadIcon />}
      onClick={() => onInvite(slotId)}
      disabled={!canWrite}
      data-testid={`invite-new-${slotId}`}
    >
      Calendar invite
    </Button>
  );
};

const SlotConflictNote: React.FC<{ slot: OpportunitySlot; collisions: readonly unknown[] }> = ({
  slot,
  collisions,
}) => {
  if (collisions.length === 0) return null;
  const word = collisions.length === 1 ? 'commitment' : 'commitments';
  return (
    <Typography variant="body2" color="warning.main" data-testid={`slot-conflict-${slot.slotId}`}>
      This overlaps a shift you are already signed up for ({collisions.length} {word}), at this or another Show &amp; Sell.
    </Typography>
  );
};

function takeBlocked(open: boolean, canSignup: boolean, signingUp: boolean): boolean {
  return !open || !canSignup || signingUp;
}

const TakePlaceButton: React.FC<{ slotId: string; blocked: boolean; onTake: (slotId: string) => void }> = ({
  slotId,
  blocked,
  onTake,
}) => (
  <Button
    size="small"
    variant="contained"
    onClick={() => onTake(slotId)}
    disabled={blocked}
    data-testid={`take-${slotId}`}
  >
    Sign up
  </Button>
);

const HeldPlaceActions: React.FC<{
  slot: OpportunitySlot;
  signup?: GqlParticipantSignupFieldsFragment;
  event: Opportunity;
  canWrite: boolean;
  onGive: (signup: GqlParticipantSignupFieldsFragment) => void;
  onInvite: (slotId: string) => void;
}> = ({ slot, signup, event, canWrite, onGive, onInvite }) => (
  <Stack direction="row" spacing={1}>
    <Button
      size="small"
      startIcon={<FileDownloadIcon />}
      onClick={() => onInvite(slot.slotId)}
      disabled={!canWrite}
      data-testid={`invite-${slot.slotId}`}
    >
      Calendar invite
    </Button>
    <Button
      size="small"
      color="error"
      onClick={() => signup !== undefined && onGive(signup)}
      disabled={!acceptsSignups(event.status) || !canWrite}
      data-testid={`give-${slot.slotId}`}
    >
      Cancel signup
    </Button>
  </Stack>
);

const CommitmentPanel: React.FC<{
  commitments: Commitment[];
  timezone: string;
  canWrite: boolean;
  onInvite: (showAndSellId: string, slotId: string) => void;
}> = ({ commitments, timezone, canWrite, onInvite }) => (
  <Card variant="outlined" sx={{ mb: 3 }} data-testid="commitment-panel">
    <CardContent>
      <Typography variant="subtitle1" gutterBottom>
        Your shifts
      </Typography>
      {commitments.length === 0 ? (
        <Typography color="text.secondary" data-testid="no-commitments">
          No Show & Sell shifts right now.
        </Typography>
      ) : (
        <Stack spacing={1}>
          {commitments.map((commitment) => (
            <CommitmentRow
              key={`${commitment.showAndSellId}:${commitment.slotId}`}
              commitment={commitment}
              timezone={timezone}
              canWrite={canWrite}
              onInvite={onInvite}
            />
          ))}
        </Stack>
      )}
    </CardContent>
  </Card>
);

const CommitmentRow: React.FC<{
  commitment: Commitment;
  timezone: string;
  canWrite: boolean;
  onInvite: (showAndSellId: string, slotId: string) => void;
}> = ({ commitment, timezone, canWrite, onInvite }) => (
  <Stack
    direction="row"
    spacing={2}
    alignItems="center"
    data-testid={`commitment-${commitment.showAndSellId}-${commitment.slotId}`}
  >
    <Typography sx={{ flexGrow: 1 }} data-testid={`commitment-when-${commitment.slotId}`}>
      {intervalLabel(commitment.startAt, commitment.endAt, timezone)}
    </Typography>
    <Button
      size="small"
      startIcon={<FileDownloadIcon />}
      onClick={() => onInvite(commitment.showAndSellId, commitment.slotId)}
      disabled={!canWrite}
      data-testid={`commitment-invite-${commitment.slotId}`}
    >
      Calendar invite
    </Button>
  </Stack>
);

function canWrite(
  ownProfiles: readonly Profile[],
  shareData: GqlListMySharesSummaryQuery | undefined,
  profileId: string,
): boolean {
  if (profileId === '') return false;
  return ownsProfile(ownProfiles, profileId) || hasWriteShare(shareData, profileId);
}

function ownsProfile(ownProfiles: readonly Profile[], profileId: string): boolean {
  return ownProfiles.some((profile) => profile.profileId === profileId);
}

function hasWriteShare(shareData: GqlListMySharesSummaryQuery | undefined, profileId: string): boolean {
  return (shareData?.listMyShares ?? []).some(
    (share) => share.profileId === profileId && (share.permissions ?? []).includes('WRITE'),
  );
}
