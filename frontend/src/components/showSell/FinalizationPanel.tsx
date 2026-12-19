/**
 * The finalization screen: what the approval would do, the Kernel's answer to it,
 * and the versions it has already produced (§5.4.1, on §5.1-§5.2 and §5.17).
 *
 * The pending picture at the top is the server's, read on every call and approved by
 * nothing (SPLIT-06). This screen never re-computes a share, a return expectation or
 * an expected-cash figure: it shows the preview's numbers beside the Kernel's inputs,
 * so the difference between "expected" and "counted" is visible as a difference and
 * not averaged away — and that difference is what has to be explained before approval
 * (FIN-04, CASH-03, CASH-04).
 *
 * Three rules decide the shape of the form:
 *
 * - **Every input is complete or nothing is sent.** One return line typed as `1.5`,
 *   or one product left uncounted, refuses the whole approval in the browser, and the
 *   other fields stay exactly as they were typed. The server's write is one atomic
 *   transaction, and a partially-sent answer would read as a saved one.
 * - **An answer belongs to the picture it was typed against.** Any read that brings a
 *   version this screen did not produce itself clears the returns, rounding and cash
 *   rather than carrying them onto the new picture, and says so: approval would otherwise
 *   send figures nobody saw (§5.4.1).
 * - **A leftover cent blocks approval, and the fix is on this screen.** `$100.00 / 3`
 *   leaves one cent the round-down cannot place; the preview names it as a blocker and
 *   the rounding table is where the Kernel places it (SPLIT-10). The draft is its own
 *   write, so the placement survives walking away and comes back on reload.
 * - **A finalized event is not edited, it is reopened.** Reopen takes a reason because
 *   the reason is kept on the suspended version forever, so the screen asks for it
 *   twice: once to type it, once to confirm what typing it does.
 *
 * Help texts are focusable buttons that toggle, not hover tooltips: a keyboard or
 * touch admin at a phone width has to be able to read why a field was refused.
 */

import React, { useState } from 'react';
import { useMutation, useQuery } from '@apollo/client/react';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import {
  FINALIZE_SHOW_AND_SELL,
  GET_SHOW_AND_SELL_FINALIZATION,
  GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  REOPEN_SHOW_AND_SELL,
  UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT,
} from '../../lib/graphql';
import {
  MAX_CASH_CENTS,
  approvalIssues,
  cashPlan,
  centsLabel,
  finalizationStateLabel,
  emptyReturnOf,
  returnPlan,
  roundingPlan,
  type CashDraft,
  type ReturnDraft,
} from '../../lib/finalization';
import { SHOW_AND_SELL_PAGE_SIZE, formatInstant } from '../../lib/showSell';
import { createWriteIntent, isOversizedWriteError, isStaleVersionError, refreshQuery } from '../../lib/units';
import { ConnectionRestNotice } from '../ConnectionRestNotice';
import { ErrorAlert, ErrorNote } from '../ErrorAlert';
import { LoadingState } from '../LoadingState';
import { QueryGate } from '../QueryGate';
import { useCompleteConnection } from '../../hooks/useCompleteConnection';
import type {
  GqlFinalizationPreviewFieldsFragment,
  GqlFinalizeShowAndSellMutation,
  GqlFinalizeShowAndSellMutationVariables,
  GqlGetShowAndSellFinalizationPreviewQuery,
  GqlUpdateShowAndSellRoundingDraftMutation,
  GqlListShowAndSellFinalizationsQuery,
  GqlReopenShowAndSellMutation,
  GqlReopenShowAndSellMutationVariables,
  GqlShowAndSellAdminFieldsFragment,
  GqlShowAndSellFinalizationFieldsFragment,
  GqlShowAndSellFinalizationSummaryFieldsFragment,
  GqlShowAndSellStatus,
} from '../../types/graphql-generated';

type Event = GqlShowAndSellAdminFieldsFragment;
type Preview = GqlFinalizationPreviewFieldsFragment;
type Share = Preview['baseAllocations'][number];
type Version = GqlShowAndSellFinalizationSummaryFieldsFragment;
type VersionDetail = GqlShowAndSellFinalizationFieldsFragment;
type Failure = (message: string | null) => void;

/** The two halves of the screen: approving the pending picture, and reading approved ones. */
type FinalizationSection = 'approval' | 'history';

interface PanelProps {
  event: Event;
  timezone: string;
  onChanged: () => Promise<unknown>;
}

const historyVariables = (showAndSellId: string) => ({
  showAndSellId,
  page: { limit: SHOW_AND_SELL_PAGE_SIZE },
});

/** Approval is only offered while the event can still be written to. */
function approvalIsOpen(status: GqlShowAndSellStatus): boolean {
  return status !== 'FINALIZED' && status !== 'CANCELLED';
}

export const FinalizationPanel: React.FC<PanelProps> = ({ event, timezone, onChanged }) => {
  const [section, setSection] = useState<FinalizationSection>('approval');
  // Bumped by every successful write. The history is a separate read from the event and
  // the preview, so a write that refreshed only the first two would leave the version
  // list showing the pre-write world: an empty history after the first approval, and the
  // version a reopen just suspended still labelled Approved.
  const [revision, setRevision] = useState(0);
  const open = approvalIsOpen(event.status);
  const preview = usePreview(event, open);
  const versions = useVersionHistory(event.showAndSellId, revision);
  const markWritten = () => setRevision((current) => current + 1);
  return (
    <Box sx={{ pt: 2 }}>
      <SectionTabs section={section} open={open} onSection={setSection} />
      <CurrentApproval versions={versions.rest.items} />
      <ReopenOrApproval
        event={event}
        open={open}
        preview={preview}
        versions={versions}
        section={section}
        timezone={timezone}
        revision={revision}
        onChanged={onChanged}
        onWritten={markWritten}
      />
    </Box>
  );
};

/** The preview read: skipped once the event is finished, because there is nothing pending. */
function usePreview(event: Event, open: boolean) {
  return useQuery<GqlGetShowAndSellFinalizationPreviewQuery>(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, {
    variables: { showAndSellId: event.showAndSellId },
    skip: !open,
    fetchPolicy: 'network-only',
  });
}

/** Every version the event has produced, with the cursor walked to the end (PAGE-01). */
function useVersionHistory(showAndSellId: string, revision: number) {
  const variables = historyVariables(showAndSellId);
  const query = useQuery<GqlListShowAndSellFinalizationsQuery>(LIST_SHOW_AND_SELL_FINALIZATIONS, { variables });
  const refetch = query.refetch;
  const seen = React.useRef(revision);
  React.useEffect(() => {
    // A write produced a version, so the list printed before it is stale by construction:
    // the first approval has to appear, and the version a reopen just suspended has to
    // change label. The list is a different read from the event and the preview, so
    // refreshing those two does not touch it.
    if (seen.current !== revision) {
      seen.current = revision;
      void refetch();
    }
  }, [revision, refetch]);
  const rest = useCompleteConnection<Version>(query.data?.showAndSellFinalizations, {
    query: LIST_SHOW_AND_SELL_FINALIZATIONS,
    field: 'showAndSellFinalizations',
    limit: SHOW_AND_SELL_PAGE_SIZE,
    variables,
  });
  return { query, rest };
}

const SectionTabs: React.FC<{
  section: FinalizationSection;
  open: boolean;
  onSection: (section: FinalizationSection) => void;
}> = ({ section, open, onSection }) => (
  <Stack direction="row" spacing={1} sx={{ mb: 2 }} flexWrap="wrap" useFlexGap>
    <Button
      variant={section === 'approval' ? 'contained' : 'outlined'}
      onClick={() => onSection('approval')}
      disabled={!open}
      data-testid="finalization-approval-section"
    >
      Approve
    </Button>
    <Button
      variant={section === 'history' ? 'contained' : 'outlined'}
      onClick={() => onSection('history')}
      data-testid="finalization-history-tab"
    >
      Version history
    </Button>
  </Stack>
);

/**
 * Where the event stands right now.
 *
 * Pending is not a stored state — it is what an event with no current approval is,
 * and it is the state every event begins in. The three stored labels come off the
 * approved version itself, and a reopen changes that chip to Suspended the moment its
 * read arrives.
 */
const CurrentApproval: React.FC<{ versions: readonly Version[] }> = ({ versions }) => {
  const current = versions.find((version) => version.status === 'APPROVED');
  return <Chip sx={{ mb: 2 }} label={finalizationStateLabel(current?.status)} data-testid="finalization-state-chip" />;
};

/** A finalized event shows the reopen card and its history; an open one shows the approval. */
const ReopenOrApproval: React.FC<
  PanelProps & {
    open: boolean;
    preview: ReturnType<typeof usePreview>;
    versions: ReturnType<typeof useVersionHistory>;
    section: FinalizationSection;
    revision: number;
    onWritten: () => void;
  }
> = ({ event, open, preview, versions, section, timezone, revision, onChanged, onWritten }) => {
  if (!open) {
    return (
      <FinishedEvent
        event={event}
        versions={versions}
        timezone={timezone}
        revision={revision}
        onChanged={onChanged}
        onWritten={onWritten}
      />
    );
  }
  if (section === 'history') {
    return <FinalizationHistory event={event} versions={versions} timezone={timezone} revision={revision} />;
  }
  return (
    <QueryGate
      query={preview}
      loading={<LoadingState minHeight="240px" />}
      failure={<ErrorAlert message="Could not load the pending finalization picture for this event." />}
    >
      <ApprovalForm
        event={event}
        preview={preview.data?.showAndSellFinalizationPreview as Preview}
        onChanged={onChanged}
        refetchPreview={preview.refetch}
        onWritten={onWritten}
      />
    </QueryGate>
  );
};

/** What a finished event offers: the reopen write, and the history under it. */
const FinishedEvent: React.FC<
  PanelProps & { versions: ReturnType<typeof useVersionHistory>; revision: number; onWritten: () => void }
> = ({ event, versions, timezone, revision, onChanged, onWritten }) => (
  <>
    <ReopenFinalization event={event} versions={versions.rest.items} onChanged={onChanged} onWritten={onWritten} />
    <FinalizationHistory event={event} versions={versions} timezone={timezone} revision={revision} />
  </>
);

/**
 * The approval: the pending picture, the Kernel's answers, and the one write that
 * turns them into an approved version.
 */
const ApprovalForm: React.FC<{
  event: Event;
  preview: Preview;
  onChanged: () => Promise<unknown>;
  refetchPreview: () => Promise<unknown>;
  onWritten: () => void;
}> = ({ event, preview, onChanged, refetchPreview, onWritten }) => {
  const [returnDrafts, setReturnDrafts] = useState<Map<string, ReturnDraft>>(new Map());
  const [roundingDrafts, setRoundingDrafts] = useState<Map<string, string>>(new Map());
  const [cash, setCash] = useState<CashDraft>({ actual: '', adjustment: '', adjustmentReason: '', explanation: '' });
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<WriteNotice>(null);
  const [approved, setApproved] = useState<VersionDetail | null>(null);
  // The draft mutation answers with the new picture. Show it at once instead of
  // waiting for the round trip: the blocker has to disappear in the same interaction
  // in which the Kernel placed the last cent (SPLIT-10).
  const [picture, setPicture] = useState<Preview>(preview);
  // The preview read owns the picture. A refetch replaces it wholesale, so the numbers on
  // the screen are always the numbers one read produced — never a picture from one round
  // trip printed beside figures refreshed from another.
  //
  // The answers belong to the picture they were typed against, which is not necessarily the
  // picture now displayed. A refetch that brings a version this screen did not produce is
  // somebody else's edit: typed returns, cents and counted cash carried onto that picture
  // would be approval inputs nobody read, and the server would accept them because the
  // version the write is aimed at is the one on the screen (§5.4.1). So the version the
  // answers were priced against is tracked, and a picture that moved underneath them — from
  // any path, not only a refused write — clears them and says so.
  const answersFor = React.useRef(preview.eventVersion);
  const producedHere = React.useRef<number | null>(null);
  const [pictureMoved, setPictureMoved] = useState<number | null>(null);
  React.useEffect(() => {
    if (!answersStillStand(preview.eventVersion, answersFor.current, producedHere.current)) {
      clearAnswers({ setReturnDrafts, setRoundingDrafts, setCash });
      setPictureMoved(preview.eventVersion);
    }
    answersFor.current = preview.eventVersion;
    producedHere.current = null;
    setPicture(preview);
  }, [preview]);
  const intent = React.useRef(createWriteIntent());
  const [saveRounding, { loading: roundingSaving }] = useMutation(UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT);
  const [finalize, { loading: approving }] = useMutation<
    GqlFinalizeShowAndSellMutation,
    GqlFinalizeShowAndSellMutationVariables
  >(FINALIZE_SHOW_AND_SELL);
  const plans = useApprovalPlans(picture, returnDrafts, roundingDrafts, cash);
  // Every write is aimed at the version the displayed picture was computed against, not at
  // the event's current version read separately. Those two numbers are equal while nothing
  // else has touched the event, and the moment they differ, approving the newer one would
  // approve figures this screen never showed anybody.
  const expectedVersion = picture.eventVersion;
  const pictureIsStale = picture.eventVersion < event.version;

  const saveDraft = async (): Promise<void> => {
    setPictureMoved(null);
    if (plans.rounding.error !== null) {
      setError(plans.rounding.error);
      return;
    }
    const assignments = plans.rounding.assignments;
    const outcome = await write(
      () =>
        saveRounding({
          variables: {
            input: {
              showAndSellId: event.showAndSellId,
              assignments,
              version: { expectedVersion },
              idempotency: {
                idempotencyKey: intent.current.keyFor({
                  showAndSellId: event.showAndSellId,
                  assignments,
                  expectedVersion,
                }),
              },
            },
          },
        }),
      setError,
      setNotice,
      'Could not save the rounding draft.',
      (result) => adoptSavedPicture(savedPictureOf(result), expectedVersion),
    );
    if (outcome === 'ok') onWritten();
    if (outcome === 'stale') clearAnswers({ setReturnDrafts, setRoundingDrafts, setCash });
    await reloadAfter(onChanged, refetchPreview);
  };

  /**
   * Adopt the picture a draft write answered with.
   *
   * The write was conditioned on `conditionedOn`, and the writer commits exactly
   * `conditionedOn + 1` — but the response is built by re-reading the live event after the
   * commit, so a higher version inside it is somebody else's edit arriving in the same
   * round trip. Only the version this write actually wrote keeps the answers; anything
   * newer is cleared and named, or the screen would approve inputs it never displayed.
   */
  const adoptSavedPicture = (saved: Preview, conditionedOn: number): void => {
    if (saved.eventVersion === conditionedOn + 1) {
      producedHere.current = saved.eventVersion;
    } else {
      clearAnswers({ setReturnDrafts, setRoundingDrafts, setCash });
      answersFor.current = saved.eventVersion;
      setPictureMoved(saved.eventVersion);
    }
    setPicture(saved);
  };

  const approve = async (): Promise<void> => {
    setPictureMoved(null);
    if (plans.problem !== null) {
      // One unusable field refuses the whole approval, and nothing is sent: a partial
      // approval would be a version nobody read.
      setError(plans.problem);
      return;
    }
    const answer = {
      returns: plans.returns.returns,
      cash: plans.cash.cash,
      roundingAssignments: plans.rounding.assignments,
      expectedVersion,
    };
    const outcome = await write(
      () =>
        finalize({
          variables: {
            input: {
              showAndSellId: event.showAndSellId,
              returns: answer.returns,
              cash: answer.cash,
              roundingAssignments: answer.roundingAssignments,
              version: { expectedVersion },
              idempotency: { idempotencyKey: intent.current.keyFor(answer) },
            },
          },
        }),
      setError,
      setNotice,
      'Could not finalize this event.',
      (result) => setApproved(approvedVersionOf(result)),
    );
    if (outcome === 'ok') onWritten();
    if (outcome === 'stale') clearAnswers({ setReturnDrafts, setRoundingDrafts, setCash });
    await reloadAfter(onChanged, refetchPreview);
  };

  return (
    <Stack spacing={2}>
      <PreviewSummary preview={picture} />
      <IssueList issues={plans.blockers} />
      <WriteNotice notice={notice} eventVersion={event.version} pictureVersion={picture.eventVersion} />
      <MovedPictureNotice version={pictureMoved} />
      <RoundingTable
        shares={picture.baseAllocations}
        unassignedCents={picture.unassignedCents}
        drafts={roundingDrafts}
        remainingCents={plans.rounding.remainingCents}
        saving={roundingSaving}
        onDraft={(profileId, value) => setRoundingDrafts((current) => new Map(current).set(profileId, value))}
        onSave={() => void saveDraft()}
      />
      <ReturnTable
        lines={picture.returnLines}
        drafts={returnDrafts}
        onDraft={(productId, draft) => setReturnDrafts((current) => new Map(current).set(productId, draft))}
      />
      <CashForm
        expectedCents={picture.cashPreview.calculatedExpectedCents}
        draft={cash}
        discrepancyCents={plans.cash.discrepancyCents}
        onDraft={setCash}
      />
      <ErrorNote message={error ?? plans.problem} />
      <ApprovedNotice version={approved} onDismiss={() => setApproved(null)} />
      <ApproveButton
        approving={approving}
        blocked={plans.blockers.length > 0 || pictureIsStale}
        onApprove={() => void approve()}
      />
    </Stack>
  );
};

/** The three answers, recomputed on every keystroke so the guidance is never one edit behind. */
function useApprovalPlans(
  preview: Preview,
  returnDrafts: Map<string, ReturnDraft>,
  roundingDrafts: Map<string, string>,
  cash: CashDraft,
) {
  const returns = returnPlan(preview.returnLines, returnDrafts);
  const rounding = roundingPlan(preview.baseAllocations, preview.unassignedCents, roundingDrafts);
  const answer = cashPlan(preview.cashPreview.calculatedExpectedCents, cash);
  return {
    returns,
    rounding,
    cash: answer,
    blockers: approvalIssues(preview),
    problem: firstError([rounding.error, returns.error, answer.error]),
  };
}

function firstError(errors: readonly (string | null)[]): string | null {
  for (const error of errors) {
    if (error !== null) return error;
  }
  return null;
}

/**
 * Whether the answers typed against one picture still stand under the next one.
 *
 * Same version: nothing moved. A version this screen produced itself — its own write
 * conditioned on the version it held and the Kernel answered that write with the figures
 * now on the screen — is the other answer that stands. Any other version is somebody
 * else's edit, and the answers have to be typed again against it.
 */
function answersStillStand(nextVersion: number, answersFor: number, producedHere: number | null): boolean {
  if (nextVersion === answersFor) return true;
  return producedHere === nextVersion;
}

/**
 * What a failed write means on this screen.
 *
 * `stale` and `oversized` arrive as the same `CONFLICT` and want opposite answers, so
 * they are separated here rather than at each call site: a stale picture is answered by
 * re-reading the row and typing the answer again, and an oversized write is answered by
 * the event holding fewer rows — re-reading changes nothing, and telling the Kernel their
 * figures are out of date sends them to fix numbers that are correct.
 */
type WriteNotice = 'stale' | 'oversized' | null;

/** One write, its failure translated once, and an optional read of what it returned. */
async function write<T>(
  run: () => Promise<T>,
  setError: Failure,
  setNotice: (notice: WriteNotice) => void,
  fallback: string,
  onSuccess?: (result: T) => void,
): Promise<'ok' | 'stale' | 'oversized' | 'failed'> {
  try {
    const result = await run();
    if (onSuccess) onSuccess(result);
    setError(null);
    setNotice(null);
    return 'ok';
  } catch (error) {
    return refuse(error, setError, setNotice, fallback);
  }
}

function refuse(
  error: unknown,
  setError: Failure,
  setNotice: (notice: WriteNotice) => void,
  fallback: string,
): 'stale' | 'oversized' | 'failed' {
  if (isOversizedWriteError(error)) {
    setNotice('oversized');
    return 'oversized';
  }
  if (isStaleVersionError(error)) {
    setNotice('stale');
    return 'stale';
  }
  setError(sentenceOf(error) ?? fallback);
  setNotice(null);
  return 'failed';
}

/**
 * After a version conflict the answer is thrown away, not carried forward.
 *
 * The typed boxes were typed against the picture that just lost. Keeping them while the
 * new picture loads would send the old answer at the new version — which is the whole
 * failure this screen exists to prevent — so the Kernel reads the reloaded figures and
 * enters the count again.
 */
function clearAnswers(setters: {
  setReturnDrafts: (value: Map<string, ReturnDraft>) => void;
  setRoundingDrafts: (value: Map<string, string>) => void;
  setCash: (value: CashDraft) => void;
}): void {
  setters.setReturnDrafts(new Map());
  setters.setRoundingDrafts(new Map());
  setters.setCash({ actual: '', adjustment: '', adjustmentReason: '', explanation: '' });
}

function sentenceOf(error: unknown): string | null {
  const message = (error as { message?: string } | undefined)?.message;
  return typeof message === 'string' && message !== '' ? message : null;
}

/** The approved version the server answered with, from the mutation result envelope. */
function savedPictureOf(result: unknown): Preview {
  const data = (result as { data?: GqlUpdateShowAndSellRoundingDraftMutation } | undefined)?.data;
  return (data?.updateShowAndSellRoundingDraft as Preview | undefined) ?? EMPTY_PICTURE;
}

/** Only used if a draft write answered with no picture at all, which the server never does. */
const EMPTY_PICTURE: Preview = {
  __typename: 'FinalizationPreview',
  wholePoolCents: 0,
  unassignedCents: 0,
  eventVersion: 0,
  baseAllocations: [],
  returnLines: [],
  cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 0 },
  issues: [],
};

function approvedVersionOf(result: unknown): VersionDetail | null {
  const data = (result as { data?: GqlFinalizeShowAndSellMutation } | undefined)?.data;
  return (data?.finalizeShowAndSell?.finalization as VersionDetail | undefined) ?? null;
}

/**
 * The reload after a write, both halves of it.
 *
 * The event carries the version and pointers the next write is checked against, and
 * the preview is the only answer about what is still pending. Refreshing one and
 * keeping the other would approve against a picture this screen already wrote past.
 */
async function reloadAfter(onChanged: () => Promise<unknown>, refetchPreview: () => Promise<unknown>): Promise<void> {
  await refreshQuery(onChanged);
  await refreshQuery(refetchPreview);
}

/**
 * What the last refusal meant, in the words the next action needs.
 *
 * A stale read says: re-read, then answer again. An oversized write says: the figures are
 * fine and the request is not — re-reading is not the fix, and saying so is what keeps a
 * Kernel from typing the same answer a fourth time.
 */
const WriteNotice: React.FC<{ notice: WriteNotice; eventVersion: number; pictureVersion?: number }> = ({
  notice,
  eventVersion,
  pictureVersion,
}) => {
  if (notice === 'oversized') return <OversizedWriteNotice />;
  if (notice !== null) return <StaleWriteNotice eventVersion={eventVersion} />;
  return <PictureStaleNotice pictureVersion={pictureVersion} eventVersion={eventVersion} />;
};

const StaleWriteNotice: React.FC<{ eventVersion: number }> = ({ eventVersion }) => (
  <Alert severity="warning" data-testid="finalization-stale-note">
    This event changed after this screen read it (event version {eventVersion}). Nothing was written, and the returns,
    rounding and cash answers on this screen have been cleared: the figures are reloaded, and the answer has to be
    entered against them.
  </Alert>
);

const OversizedWriteNotice: React.FC = () => (
  <Alert severity="error" data-testid="finalization-oversized-note">
    This write is too large for one atomic transaction, so nothing was written. Your figures are not out of date — the
    event holds more rows than one write can carry. Re-reading it will not help: the event has to hold less (release
    stock it no longer needs, or correct the sales) before an approval can land.
  </Alert>
);

const MovedPictureNotice: React.FC<{ version: number | null }> = ({ version }) => {
  if (version === null) return null;
  return (
    <Alert severity="warning" data-testid="finalization-picture-moved">
      The event moved to version {version} while this screen held its answers, so the returns, rounding and cash were
      cleared rather than carried onto a picture nobody read. A rounding draft saved here may already be committed; the
      approval has to be answered again against the figures above.
    </Alert>
  );
};

/** The picture is older than the row it describes: approval waits for a re-read. */
const PictureStaleNotice: React.FC<{ pictureVersion: number | undefined; eventVersion: number }> = ({
  pictureVersion,
  eventVersion,
}) => {
  if (pictureVersion === undefined || pictureVersion >= eventVersion) return null;
  return (
    <Alert severity="warning" data-testid="finalization-picture-stale-note">
      The picture on this screen was computed against event version {pictureVersion}, and the event is now at version{' '}
      {eventVersion}. Nothing on it is approved until it is re-read; approving it would approve numbers this screen
      never showed.
    </Alert>
  );
};

/** The picture the server computed: pool, leftover cents, expected cash, who is in the split. */
const PreviewSummary: React.FC<{ preview: Preview }> = ({ preview }) => (
  <Card variant="outlined" data-testid="finalization-preview">
    <CardContent>
      <Typography variant="subtitle1" gutterBottom>
        Pending picture, computed just now
      </Typography>
      <Stack direction="row" spacing={3} flexWrap="wrap" useFlexGap>
        <Typography data-testid="finalization-pool">Sales pool {centsLabel(preview.wholePoolCents)}</Typography>
        <UnassignedNotice unassignedCents={preview.unassignedCents} />
        <Typography data-testid="finalization-expected-cash">
          Expected cash {centsLabel(preview.cashPreview.calculatedExpectedCents)}
        </Typography>
        <ParticipantCount shares={preview.baseAllocations} />
      </Stack>
    </CardContent>
  </Card>
);

const UnassignedNotice: React.FC<{ unassignedCents: number }> = ({ unassignedCents }) => (
  <Typography data-testid="finalization-unassigned">
    {unassignedCents} leftover {unassignedCents === 1 ? 'cent' : 'cents'} from the split
  </Typography>
);

const ParticipantCount: React.FC<{ shares: readonly Share[] }> = ({ shares }) => (
  <Typography data-testid="finalization-participants">
    {shares.length} {shares.length === 1 ? 'Scout' : 'Scouts'} with confirmed work
  </Typography>
);

/** Why approval would be refused, each one attached to the field that answers it. */
const IssueList: React.FC<{ issues: string[] }> = ({ issues }) => {
  if (issues.length === 0) return null;
  return (
    <Alert severity="warning" data-testid="finalization-issues" aria-live="polite">
      <Typography gutterBottom>Approval is not available yet:</Typography>
      <ul>
        {issues.map((issue) => (
          <li key={issue}>{issue}</li>
        ))}
      </ul>
    </Alert>
  );
};

const ApproveButton: React.FC<{ approving: boolean; blocked: boolean; onApprove: () => void }> = ({
  approving,
  blocked,
  onApprove,
}) => (
  <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap" useFlexGap>
    <Button variant="contained" onClick={onApprove} disabled={approving || blocked} data-testid="finalize-event">
      {approving ? 'Finalizing…' : 'Finalize and approve credit'}
    </Button>
    <Typography variant="body2" color="text.secondary" data-testid="finalization-version-note">
      Approval is one transaction: returns, cash and the rounding answer land together, or nothing does.
    </Typography>
  </Stack>
);

/**
 * The rounding answer.
 *
 * A cents column starts at the saved draft, so reloading does not lose the placement,
 * and each row shows base + draft as that Scout's pending amount. The leftover is
 * named inside the table, because the table is where it gets placed.
 */
const RoundingTable: React.FC<{
  shares: readonly Share[];
  unassignedCents: number;
  drafts: ReadonlyMap<string, string>;
  remainingCents: number;
  saving: boolean;
  onDraft: (profileId: string, value: string) => void;
  onSave: () => void;
}> = ({ shares, unassignedCents, drafts, remainingCents, saving, onDraft, onSave }) => {
  const [help, setHelp] = useState(false);
  return (
    <Card variant="outlined" data-testid="rounding-card">
      <CardContent>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }} flexWrap="wrap" useFlexGap>
          <Typography variant="subtitle1">Rounding of the leftover cents</Typography>
          <Button
            size="small"
            onClick={() => setHelp((current) => !current)}
            aria-expanded={help}
            aria-controls="rounding-help-text"
            data-testid="rounding-help-toggle"
          >
            Why this exists
          </Button>
        </Stack>
        {help ? <RoundingHelp /> : null}
        <Box sx={{ overflowX: 'auto' }}>
          <Table size="small" aria-label="Rounding draft for this event">
            <TableHead>
              <TableRow>
                <TableCell>Scout</TableCell>
                <TableCell>Confirmed minutes</TableCell>
                <TableCell>Base share</TableCell>
                <TableCell>Draft cents</TableCell>
                <TableCell>Pending amount</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {shares.map((share) => (
                <RoundingRow
                  key={share.profileId}
                  share={share}
                  value={drafts.get(share.profileId) ?? String(share.roundingCreditCents)}
                  saving={saving}
                  onDraft={onDraft}
                />
              ))}
            </TableBody>
          </Table>
        </Box>
        <Stack direction="row" spacing={2} alignItems="center" sx={{ pt: 1 }} flexWrap="wrap" useFlexGap>
          <Button variant="outlined" onClick={onSave} disabled={saving} data-testid="save-rounding-draft">
            {saving ? 'Saving…' : 'Save rounding draft'}
          </Button>
          <Typography variant="body2" color="text.secondary" data-testid="rounding-remaining">
            {unassignedCents} {unassignedCents === 1 ? 'cent' : 'cents'} to place; {remainingCents} still unplaced.
          </Typography>
        </Stack>
      </CardContent>
    </Card>
  );
};

const RoundingHelp: React.FC = () => (
  <Typography id="rounding-help-text" variant="body2" color="text.secondary" data-testid="rounding-help-text">
    A pool split equally or by confirmed minutes rounds each Scout's share down to whole cents and can leave a residue:
    $100.00 across three equal Scouts is $33.33 each with one cent unplaced. Nobody may keep it silently, and no share
    may be rounded up on its own, so the Kernel assigns the residue here — one whole cent at a time, never more than the
    residue — and approval waits until every cent has a Scout.
  </Typography>
);

const RoundingRow: React.FC<{
  share: Share;
  value: string;
  saving: boolean;
  onDraft: (profileId: string, value: string) => void;
}> = ({ share, value, saving, onDraft }) => (
  <TableRow data-testid={`rounding-row-${share.profileId}`}>
    <TableCell data-testid={`rounding-scout-${share.profileId}`}>{share.profileId}</TableCell>
    <TableCell data-testid={`rounding-minutes-${share.profileId}`}>{share.actualMinutes}</TableCell>
    <TableCell data-testid={`rounding-base-${share.profileId}`}>{centsLabel(share.baseAmountCents)}</TableCell>
    <TableCell>
      <TextField
        size="small"
        inputMode="numeric"
        value={value}
        onChange={(input) => onDraft(share.profileId, input.target.value)}
        disabled={saving}
        inputProps={{
          'data-testid': `rounding-cents-${share.profileId}`,
          'aria-label': `Rounding cents for Scout ${share.profileId}`,
        }}
        sx={{ width: 90 }}
      />
    </TableCell>
    <TableCell data-testid={`rounding-total-${share.profileId}`}>{centsLabel(share.amountCents)}</TableCell>
  </TableRow>
);

/** The return count: one integer per product the event holds, with a reason on a variance. */
const ReturnTable: React.FC<{
  lines: Preview['returnLines'];
  drafts: ReadonlyMap<string, ReturnDraft>;
  onDraft: (productId: string, draft: ReturnDraft) => void;
}> = ({ lines, drafts, onDraft }) => {
  if (lines.length === 0) {
    return (
      <Alert severity="info" data-testid="return-nothing-note">
        This event holds no stock to count back, so there is nothing to return. Approval records an empty return set.
      </Alert>
    );
  }
  return (
    <Card variant="outlined" data-testid="return-card">
      <CardContent>
        <Typography variant="subtitle1" gutterBottom>
          Physical count of what came back
        </Typography>
        <Box sx={{ overflowX: 'auto' }}>
          <Table size="small" aria-label="Returns at finalization">
            <TableHead>
              <TableRow>
                <TableCell>Product</TableCell>
                <TableCell>Held</TableCell>
                <TableCell>Sold</TableCell>
                <TableCell>Expected back</TableCell>
                <TableCell>Actually back</TableCell>
                <TableCell>Why it differs</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {lines.map((line) => (
                <ReturnRow
                  key={line.productId}
                  line={line}
                  draft={drafts.get(line.productId) ?? emptyReturnOf(line)}
                  onDraft={onDraft}
                />
              ))}
            </TableBody>
          </Table>
        </Box>
      </CardContent>
    </Card>
  );
};

const ReturnRow: React.FC<{
  line: Preview['returnLines'][number];
  draft: ReturnDraft;
  onDraft: (productId: string, draft: ReturnDraft) => void;
}> = ({ line, draft, onDraft }) => (
  <TableRow data-testid={`return-row-${line.productId}`}>
    <TableCell data-testid={`return-product-${line.productId}`}>{line.productId}</TableCell>
    <TableCell>{line.allocatedQty}</TableCell>
    <TableCell>{line.soldQty}</TableCell>
    <TableCell data-testid={`return-expected-${line.productId}`}>{line.expectedQty}</TableCell>
    <TableCell>
      <TextField
        size="small"
        inputMode="numeric"
        value={draft.actual}
        onChange={(input) => onDraft(line.productId, { ...draft, actual: input.target.value })}
        inputProps={{
          'data-testid': `return-actual-${line.productId}`,
          'aria-label': `Boxes actually returned for ${line.productId}`,
        }}
        sx={{ width: 90 }}
      />
    </TableCell>
    <TableCell>
      <TextField
        size="small"
        value={draft.reason}
        onChange={(input) => onDraft(line.productId, { ...draft, reason: input.target.value })}
        inputProps={{
          'data-testid': `return-reason-${line.productId}`,
          'aria-label': `Why the returned count differs for ${line.productId}`,
        }}
        sx={{ width: 220 }}
      />
    </TableCell>
  </TableRow>
);

/** The counted cash, the manual adjustment, and the explanation each one can require. */
const CashForm: React.FC<{
  expectedCents: number;
  draft: CashDraft;
  discrepancyCents: number;
  onDraft: (draft: CashDraft) => void;
}> = ({ expectedCents, draft, discrepancyCents, onDraft }) => (
  <Card variant="outlined" data-testid="cash-card">
    <CardContent>
      <Typography variant="subtitle1" gutterBottom>
        Cash count
      </Typography>
      <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap alignItems="center">
        <Typography data-testid="cash-expected">
          Expected from payment snapshots: {centsLabel(expectedCents)}
        </Typography>
        <Typography data-testid="cash-discrepancy">Counted differs by {centsLabel(discrepancyCents)}</Typography>
      </Stack>
      <Stack direction="row" spacing={2} sx={{ pt: 1 }} flexWrap="wrap" useFlexGap>
        <CashField
          testId="cash-actual"
          label="Cash counted, in whole cents"
          value={draft.actual}
          width={140}
          numeric
          onChange={(value) => onDraft({ ...draft, actual: value })}
        />
        <CashField
          testId="cash-adjustment"
          label="Manual cash adjustment, in whole cents"
          value={draft.adjustment}
          width={140}
          numeric
          onChange={(value) => onDraft({ ...draft, adjustment: value })}
        />
        <CashField
          testId="cash-adjustment-reason"
          label="Reason for the manual cash adjustment"
          value={draft.adjustmentReason}
          width={240}
          onChange={(value) => onDraft({ ...draft, adjustmentReason: value })}
        />
        <CashField
          testId="cash-explanation"
          label="Explanation of the cash difference"
          value={draft.explanation}
          width={280}
          onChange={(value) => onDraft({ ...draft, explanation: value })}
        />
      </Stack>
      <Typography variant="body2" color="text.secondary" data-testid="cash-guidance">
        Counted cash is whole cents, up to {MAX_CASH_CENTS.toLocaleString('en-US')} cents. An adjustment needs its
        reason, and any difference between counted and expected needs an explanation — both are kept on the approved
        version.
      </Typography>
    </CardContent>
  </Card>
);

const CashField: React.FC<{
  testId: string;
  label: string;
  value: string;
  width: number;
  numeric?: boolean;
  onChange: (value: string) => void;
}> = ({ testId, label, value, width, numeric, onChange }) => (
  <TextField
    size="small"
    inputMode={numeric ? 'numeric' : undefined}
    value={value}
    onChange={(input) => onChange(input.target.value)}
    inputProps={{ 'data-testid': testId, 'aria-label': label }}
    sx={{ width }}
  />
);

const ApprovedNotice: React.FC<{ version: VersionDetail | null; onDismiss: () => void }> = ({ version, onDismiss }) => {
  if (version === null) return null;
  return (
    <Alert severity="success" data-testid="approved-notice" action={<Button onClick={onDismiss}>Dismiss</Button>}>
      Version {version.versionNumber} approved: {centsLabel(version.wholePoolCents)} split, credit is{' '}
      {finalizationStateLabel(version.status).toLowerCase()}.
    </Alert>
  );
};

/**
 * Reopen: the one way a finalized event becomes editable again.
 *
 * The reason is required before the confirmation is even offered, because the reason
 * is written onto the suspended version and cannot be added afterwards.
 */
const ReopenFinalization: React.FC<{
  event: Event;
  versions: readonly Version[];
  onChanged: () => Promise<unknown>;
  onWritten: () => void;
}> = ({ event, versions, onChanged, onWritten }) => {
  const [reason, setReason] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<WriteNotice>(null);
  const [done, setDone] = useState<VersionDetail | null>(null);
  const intent = React.useRef(createWriteIntent());
  const [reopen, { loading }] = useMutation<GqlReopenShowAndSellMutation, GqlReopenShowAndSellMutationVariables>(
    REOPEN_SHOW_AND_SELL,
  );
  const current = versions.find((version) => version.status === 'APPROVED');

  const submit = async (): Promise<void> => {
    const trimmed = reason.trim();
    if (trimmed === '') {
      setConfirming(false);
      setError('Say why the approved version is being set aside. The reason is kept on it permanently.');
      return;
    }
    const outcome = await write(
      () =>
        reopen({
          variables: {
            input: {
              showAndSellId: event.showAndSellId,
              reason: trimmed,
              version: { expectedVersion: event.version },
              idempotency: {
                idempotencyKey: intent.current.keyFor({
                  showAndSellId: event.showAndSellId,
                  reason: trimmed,
                  expectedVersion: event.version,
                }),
              },
            },
          },
        }),
      setError,
      setNotice,
      'Could not reopen this event.',
      (result) => setDone(reopenedVersionOf(result)),
    );
    if (outcome === 'ok') onWritten();
    setReason('');
    setConfirming(false);
    await refreshQuery(onChanged);
  };

  return (
    <Card variant="outlined" sx={{ mb: 2 }} data-testid="reopen-card">
      <CardContent>
        <ReopenHeader current={current} />
        <Typography color="text.secondary" gutterBottom>
          Approved credit is suspended and every version is kept; sales, work, obligations and returned stock are
          untouched. A reopened event is corrected and approved again as a new version.
        </Typography>
        <WriteNotice notice={notice} eventVersion={event.version} />
        <Stack direction="row" spacing={2} flexWrap="wrap" useFlexGap alignItems="center">
          <TextField
            size="small"
            value={reason}
            onChange={(input) => setReason(input.target.value)}
            disabled={loading}
            inputProps={{ 'data-testid': 'reopen-reason', 'aria-label': 'Reason for reopening this event' }}
            sx={{ width: 320 }}
          />
          <Button
            variant="outlined"
            color="warning"
            onClick={() => setConfirming(true)}
            disabled={loading || reason.trim() === ''}
            data-testid="reopen-request"
          >
            Reopen for correction
          </Button>
        </Stack>
        {confirming ? (
          <ReopenConfirm
            loading={loading}
            reason={reason}
            current={current}
            onYes={() => void submit()}
            onNo={() => setConfirming(false)}
          />
        ) : null}
        <ErrorNote message={error} />
        <ReopenedNotice version={done} />
      </CardContent>
    </Card>
  );
};

const ReopenHeader: React.FC<{ current: Version | undefined }> = ({ current }) => (
  <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
    <Typography variant="subtitle1" data-testid="reopen-current-version">
      Finalized with version {current?.versionNumber ?? 'none'}
    </Typography>
    <Chip label={finalizationStateLabel(current?.status)} data-testid="reopen-state-chip" />
  </Stack>
);

/** The suspended version the reopen answered with. */
function reopenedVersionOf(result: unknown): VersionDetail | null {
  const data = (result as { data?: GqlReopenShowAndSellMutation } | undefined)?.data;
  return (data?.reopenShowAndSell?.finalization as VersionDetail | undefined) ?? null;
}

const ReopenConfirm: React.FC<{
  loading: boolean;
  reason: string;
  current: Version | undefined;
  onYes: () => void;
  onNo: () => void;
}> = ({ loading, reason, current, onYes, onNo }) => (
  <Alert severity="warning" sx={{ mt: 1 }} data-testid="reopen-confirm">
    <Typography gutterBottom>
      Reopening suspends version {current?.versionNumber ?? ''}. Its credit stops counting toward totals the moment it
      is set aside, and this reason stays on that version permanently: “{reason.trim()}”.
    </Typography>
    <Stack direction="row" spacing={1}>
      <Button variant="contained" color="warning" onClick={onYes} disabled={loading} data-testid="reopen-confirm-yes">
        {loading ? 'Reopening…' : 'Yes, reopen it'}
      </Button>
      <Button onClick={onNo} data-testid="reopen-confirm-no">
        Cancel
      </Button>
    </Stack>
  </Alert>
);

const ReopenedNotice: React.FC<{ version: VersionDetail | null }> = ({ version }) => {
  if (version === null) return null;
  return (
    <Typography variant="body2" color="text.secondary" data-testid="reopen-done" sx={{ pt: 1 }}>
      Reopened: version {version.versionNumber} is {finalizationStateLabel(version.status).toLowerCase()}, and its
      credit no longer counts toward totals.
    </Typography>
  );
};

/**
 * The version history: every version the event has produced, and the record of the
 * one that was opened.
 *
 * A version is never rewritten, so the history is the only place an admin can read
 * what an approval actually said after a reopen moved the live rows.
 */
const FinalizationHistory: React.FC<{
  event: Event;
  versions: ReturnType<typeof useVersionHistory>;
  timezone: string;
  revision: number;
}> = ({ event, versions, timezone, revision }) => {
  const [selected, setSelected] = useState<string | null>(null);
  const gate = historyGate(versions);
  if (gate !== null) return gate;
  return (
    <Stack spacing={2}>
      <HistoryTable versions={versions.rest.items} selected={selected} onSelect={setSelected} timezone={timezone} />
      <ConnectionRestNotice loading={versions.rest.loadingRest} failed={versions.rest.failedRest} />
      {/* Re-mounted after every write: the version this screen approved or suspended is
          in the store under the same id, and a detail card that keeps its old answer
          would show a suspended version as approved. */}
      <VersionDetailCard
        key={`${selected ?? 'none'}#${revision}`}
        event={event}
        selected={selected}
        timezone={timezone}
      />
    </Stack>
  );
};

/**
 * What the history read allows this screen to say.
 *
 * A failed read must not print as an empty one: "this event has no approved version yet"
 * is a fact about the event, and a screen cannot learn it from a read that answered with
 * an error.
 */
function historyGate(versions: ReturnType<typeof useVersionHistory>): React.ReactElement | null {
  if (versions.query.error) return <ErrorAlert message="Could not read this event's version history." />;
  if (versions.query.loading && versions.rest.items.length === 0) return <LoadingState minHeight="200px" />;
  if (versions.rest.items.length === 0) {
    return (
      <Alert severity="info" data-testid="history-empty">
        This event has no approved version yet. History begins with the first approval.
      </Alert>
    );
  }
  return null;
}

const HistoryTable: React.FC<{
  versions: readonly Version[];
  selected: string | null;
  onSelect: (finalizationId: string) => void;
  timezone: string;
}> = ({ versions, selected, onSelect, timezone }) => (
  <Box sx={{ overflowX: 'auto' }}>
    <Table size="small" aria-label="Finalization versions">
      <TableHead>
        <TableRow>
          <TableCell>Version</TableCell>
          <TableCell>State</TableCell>
          <TableCell>Approved</TableCell>
          <TableCell>Replaces</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {versions.map((version) => (
          <HistoryRow
            key={version.finalizationId}
            version={version}
            selected={selected === version.finalizationId}
            onSelect={onSelect}
            timezone={timezone}
          />
        ))}
      </TableBody>
    </Table>
  </Box>
);

const HistoryRow: React.FC<{
  version: Version;
  selected: boolean;
  onSelect: (finalizationId: string) => void;
  timezone: string;
}> = ({ version, selected, onSelect, timezone }) => (
  <TableRow data-testid={`history-row-${version.versionNumber}`}>
    <TableCell>
      <Button
        onClick={() => onSelect(version.finalizationId)}
        aria-current={selected ? 'true' : undefined}
        data-testid={`history-select-${version.versionNumber}`}
      >
        {version.versionNumber}
      </Button>
    </TableCell>
    <TableCell data-testid={`history-state-${version.versionNumber}`}>
      {finalizationStateLabel(version.status)}
    </TableCell>
    <TableCell data-testid={`history-approved-${version.versionNumber}`}>
      {formatInstant(version.approvedAt, timezone)}
    </TableCell>
    <TableCell data-testid={`history-previous-${version.versionNumber}`}>
      {version.previousFinalizationId ? 'the version before it' : 'nothing — this was the first approval'}
    </TableCell>
  </TableRow>
);

const VersionDetailCard: React.FC<{ event: Event; selected: string | null; timezone: string }> = ({
  event,
  selected,
  timezone,
}) => {
  const detail = useQuery(GET_SHOW_AND_SELL_FINALIZATION, {
    variables: { showAndSellId: event.showAndSellId, finalizationId: selected ?? '' },
    skip: selected === null,
  });
  if (selected === null) {
    return (
      <Typography color="text.secondary" data-testid="history-prompt">
        Choose a version to read exactly what that approval recorded: the pool, the cash reconciliation, and who acted.
      </Typography>
    );
  }
  // The read itself can answer in three ways, and each needs its own sentence. A refused
  // read is an unavailable fact; a read that answers with nothing is a version no longer on
  // this event's history — the resolver returns null for exactly that, and an empty card
  // would claim a version the books no longer hold.
  if (detail.error) {
    return <ErrorAlert message="Could not read that version." data-testid="history-detail-failed" />;
  }
  return (
    <QueryGate
      query={detail}
      loading={<LoadingState minHeight="160px" />}
      failure={<ErrorAlert message="Could not read that version." data-testid="history-detail-failed" />}
    >
      <VersionOrMissing
        version={
          (detail.data as { showAndSellFinalization?: VersionDetail | null } | undefined)?.showAndSellFinalization
        }
        timezone={timezone}
      />
    </QueryGate>
  );
};

/** One version read back, or the sentence that says it is no longer there. */
const VersionOrMissing: React.FC<{ version: VersionDetail | null | undefined; timezone: string }> = ({
  version,
  timezone,
}) => {
  if (version === null || version === undefined) {
    return (
      <ErrorAlert
        message="That version is no longer recorded for this event. Nothing here was changed."
        data-testid="history-detail-missing"
      />
    );
  }
  return <VersionRecord version={version} timezone={timezone} />;
};

const VersionRecord: React.FC<{ version: VersionDetail; timezone: string }> = ({ version, timezone }) => {
  return (
    <Card variant="outlined" data-testid={`version-record-${version.versionNumber}`}>
      <CardContent>
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
          <Typography variant="subtitle1">Version {version.versionNumber}</Typography>
          <Chip label={finalizationStateLabel(version.status)} data-testid={`version-state-${version.versionNumber}`} />
        </Stack>
        <Stack spacing={0.5}>
          <Typography data-testid={`version-pool-${version.versionNumber}`}>
            Pool {centsLabel(version.wholePoolCents)} split by {version.splitMethod}
          </Typography>
          <VersionCash version={version} />
          <VersionActor version={version} timezone={timezone} />
          <VersionSuspension version={version} timezone={timezone} />
        </Stack>
      </CardContent>
    </Card>
  );
};

/**
 * What the approval recorded about cash, in the order the reconciliation was built.
 *
 * The adjusted expectation and the two explanations are what make the record auditable:
 * an approval that only printed the computed expectation and the counted total would
 * leave the Kernel's own adjustment and the reason for a difference unattributed, and
 * §11.2 keeps both on the version precisely so a later reader can tell a corrected count
 * from an unexplained one.
 */
const VersionCash: React.FC<{ version: VersionDetail }> = ({ version }) => (
  <Stack spacing={0.25}>
    <Typography color="text.secondary" data-testid={`version-cash-${version.versionNumber}`}>
      Expected {centsLabel(version.cash.calculatedExpectedCents)} · adjustment{' '}
      {centsLabel(version.cash.manualAdjustmentCents)} to {centsLabel(version.cash.adjustedExpectedCents)} · counted{' '}
      {centsLabel(version.cash.actualCashCents)} · difference {centsLabel(version.cash.discrepancyCents)}
    </Typography>
    <VersionCashReason version={version} />
    <VersionCashExplanation version={version} />
  </Stack>
);

/** The reason an approval gave for moving the expected cash by hand. */
const VersionCashReason: React.FC<{ version: VersionDetail }> = ({ version }) =>
  version.cash.manualAdjustmentReason ? (
    <Typography color="text.secondary" data-testid={`version-cash-reason-${version.versionNumber}`}>
      Adjustment reason: {version.cash.manualAdjustmentReason}
    </Typography>
  ) : null;

/** What the Kernel wrote to explain cash that did not match the expectation. */
const VersionCashExplanation: React.FC<{ version: VersionDetail }> = ({ version }) =>
  version.cash.discrepancyExplanation ? (
    <Typography color="text.secondary" data-testid={`version-cash-explanation-${version.versionNumber}`}>
      Difference explained: {version.cash.discrepancyExplanation}
    </Typography>
  ) : null;

const VersionActor: React.FC<{ version: VersionDetail; timezone: string }> = ({ version, timezone }) => (
  <Typography color="text.secondary" data-testid={`version-actor-${version.versionNumber}`}>
    Approved by {version.approvedByAccountId} at {formatInstant(version.approvedAt, timezone)}, against event version{' '}
    {version.sourceEventVersion}.
  </Typography>
);

const VersionSuspension: React.FC<{ version: VersionDetail; timezone: string }> = ({ version, timezone }) => {
  if (version.suspensionReason === null || version.suspensionReason === undefined) return null;
  return (
    <Typography color="text.secondary" data-testid={`version-suspension-${version.versionNumber}`}>
      Suspended by {version.suspendedByAccountId} at {formatInstant(String(version.suspendedAt), timezone)}:{' '}
      {version.suspensionReason}
    </Typography>
  );
};
