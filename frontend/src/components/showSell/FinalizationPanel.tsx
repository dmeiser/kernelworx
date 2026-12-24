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
  GET_UNIT_CAMPAIGN_CATALOG,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  LIST_UNIT_CAMPAIGN_ROSTER,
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
import { SHOW_AND_SELL_PAGE_SIZE, formatInstant, splitMethodLabel } from '../../lib/showSell';
import { UNIT_PAGE_SIZE, createWriteIntent, isOversizedWriteError, isStaleVersionError, refreshQuery } from '../../lib/units';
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
  GqlGetUnitCampaignCatalogQuery,
  GqlUpdateShowAndSellRoundingDraftMutation,
  GqlListShowAndSellFinalizationsQuery,
  GqlListUnitCampaignRosterQuery,
  GqlReopenShowAndSellMutation,
  GqlReopenShowAndSellMutationVariables,
  GqlShowAndSellAdminFieldsFragment,
  GqlShowAndSellFinalizationFieldsFragment,
  GqlShowAndSellFinalizationSummaryFieldsFragment,
  GqlShowAndSellStatus,
  GqlUnitCampaignMembershipFieldsFragment,
} from '../../types/graphql-generated';

type Event = GqlShowAndSellAdminFieldsFragment;
type Preview = GqlFinalizationPreviewFieldsFragment;
type Share = Preview['baseAllocations'][number];
type Version = GqlShowAndSellFinalizationSummaryFieldsFragment;
type VersionDetail = GqlShowAndSellFinalizationFieldsFragment;
type Failure = (message: string | null) => void;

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

function approvalIsOpen(status: GqlShowAndSellStatus): boolean {
  return status !== 'FINALIZED' && status !== 'CANCELLED';
}

export const FinalizationPanel: React.FC<PanelProps> = ({ event, timezone, onChanged }) => {
  const [section, setSection] = useState<FinalizationSection>('approval');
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

function usePreview(event: Event, open: boolean) {
  return useQuery<GqlGetShowAndSellFinalizationPreviewQuery>(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, {
    variables: { showAndSellId: event.showAndSellId },
    skip: !open,
    fetchPolicy: 'network-only',
  });
}

function useVersionHistory(showAndSellId: string, revision: number) {
  const variables = historyVariables(showAndSellId);
  const query = useQuery<GqlListShowAndSellFinalizationsQuery>(LIST_SHOW_AND_SELL_FINALIZATIONS, { variables });
  const rest = useCompleteConnection<Version>(query.data?.showAndSellFinalizations, {
    query: LIST_SHOW_AND_SELL_FINALIZATIONS,
    field: 'showAndSellFinalizations',
    limit: SHOW_AND_SELL_PAGE_SIZE,
    variables,
  });
  const refetch = query.refetch;
  const refresh = rest.refresh;
  const seen = React.useRef(revision);
  React.useEffect(() => {
    if (seen.current !== revision) {
      seen.current = revision;
      void refreshQuery(() => refresh(() => refetch()));
    }
  }, [revision, refetch, refresh]);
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

const CurrentApproval: React.FC<{ versions: readonly Version[] }> = ({ versions }) => {
  const current = versions.find((version) => version.status === 'APPROVED');
  return <Chip sx={{ mb: 2 }} label={finalizationStateLabel(current?.status)} data-testid="finalization-state-chip" />;
};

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

const FinishedEvent: React.FC<
  PanelProps & { versions: ReturnType<typeof useVersionHistory>; revision: number; onWritten: () => void }
> = ({ event, versions, timezone, revision, onChanged, onWritten }) => (
  <>
    <ReopenFinalization event={event} versions={versions.rest.items} onChanged={onChanged} onWritten={onWritten} />
    <FinalizationHistory event={event} versions={versions} timezone={timezone} revision={revision} />
  </>
);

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
  const [picture, setPicture] = useState<Preview>(preview);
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
  const catalog = useQuery<GqlGetUnitCampaignCatalogQuery>(GET_UNIT_CAMPAIGN_CATALOG, {
    variables: { unitCampaignId: event.unitCampaignId },
  });
  const rosterVariables = { unitCampaignId: event.unitCampaignId, page: { limit: UNIT_PAGE_SIZE } };
  const roster = useQuery<GqlListUnitCampaignRosterQuery>(LIST_UNIT_CAMPAIGN_ROSTER, {
    variables: rosterVariables,
  });
  const completeRoster = useCompleteConnection<GqlUnitCampaignMembershipFieldsFragment>(
    roster.data?.unitCampaignRoster,
    {
      query: LIST_UNIT_CAMPAIGN_ROSTER,
      field: 'unitCampaignRoster',
      limit: UNIT_PAGE_SIZE,
      variables: { unitCampaignId: event.unitCampaignId },
    },
  );
  const productNames = React.useMemo(() => {
    const products = catalog.data?.unitCampaignCatalog?.products ?? [];
    return new Map(products.map((product) => [product.productId, product.productName]));
  }, [catalog.data]);
  const scoutNames = React.useMemo(() => {
    const names = new Map<string, string>();
    for (const member of completeRoster.items) {
      if (member.scoutName) names.set(member.profileId, member.scoutName);
    }
    return names;
  }, [completeRoster.items]);
  const [saveRounding, { loading: roundingSaving }] = useMutation(UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT);
  const [finalize, { loading: approving }] = useMutation<
    GqlFinalizeShowAndSellMutation,
    GqlFinalizeShowAndSellMutationVariables
  >(FINALIZE_SHOW_AND_SELL);
  const plans = useApprovalPlans(picture, returnDrafts, roundingDrafts, cash, productNames, scoutNames);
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
    if (outcome === 'ok') {
      onWritten();
      intent.current.reset();
    }
    if (outcome === 'stale') clearAnswers({ setReturnDrafts, setRoundingDrafts, setCash });
    await reloadAfter(onChanged, refetchPreview);
  };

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
              idempotency: { idempotencyKey: intent.current.keyFor({ ...answer, showAndSellId: event.showAndSellId }) },
            },
          },
        }),
      setError,
      setNotice,
      'Could not finalize this event.',
      (result) => setApproved(approvedVersionOf(result)),
    );
    if (outcome === 'ok') {
      onWritten();
      intent.current.reset();
    }
    if (outcome === 'stale') clearAnswers({ setReturnDrafts, setRoundingDrafts, setCash });
    await reloadAfter(onChanged, refetchPreview);
  };

  return (
    <Stack spacing={2}>
      <PreviewSummary preview={picture} />
      <IssueList issues={plans.blockers} />
      <WriteNotice notice={notice} eventVersion={event.version} pictureVersion={picture.eventVersion} />
      <MovedPictureNotice version={pictureMoved} />
      <LookupStatusNotes
        loading={anyTrue(catalog.loading, roster.loading, completeRoster.loadingRest)}
        catalogFailed={catalog.error !== undefined}
        rosterFailed={roster.error !== undefined}
        restFailed={completeRoster.failedRest}
        onRetryCatalog={() => void catalog.refetch()}
        onRetryRoster={() => void roster.refetch()}
        onRetryRest={completeRoster.retry}
      />
      <RoundingTable
        shares={picture.baseAllocations}
        scoutNames={scoutNames}
        unassignedCents={picture.unassignedCents}
        drafts={roundingDrafts}
        remainingCents={plans.rounding.remainingCents}
        saving={roundingSaving}
        onDraft={(profileId, value) => setRoundingDrafts((current) => new Map(current).set(profileId, value))}
        onSave={() => void saveDraft()}
      />
      <ReturnTable
        lines={picture.returnLines}
        productNames={productNames}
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

function anyTrue(...flags: boolean[]): boolean {
  return flags.some(Boolean);
}

const LookupStatusNotes: React.FC<{
  loading: boolean;
  catalogFailed: boolean;
  rosterFailed: boolean;
  restFailed: boolean;
  onRetryCatalog: () => void;
  onRetryRoster: () => void;
  onRetryRest: () => void;
}> = ({ loading, catalogFailed, rosterFailed, restFailed, onRetryCatalog, onRetryRoster, onRetryRest }) => (
  <>
    {loading ? (
      <Typography variant="body2" color="text.secondary" data-testid="finalization-names-loading">
        Loading Scout and product names…
      </Typography>
    ) : null}
    {catalogFailed ? (
      <Box data-testid="finalization-catalog-error">
        <ErrorNote message="Could not load the product catalog, so product names may be incomplete." />
        <Button size="small" onClick={onRetryCatalog} data-testid="finalization-catalog-retry">
          Retry catalog
        </Button>
      </Box>
    ) : null}
    {rosterFailed ? (
      <Box data-testid="finalization-roster-error">
        <ErrorNote message="Could not load the Scout roster, so Scout names may be incomplete." />
        <Button size="small" onClick={onRetryRoster} data-testid="finalization-roster-retry">
          Retry Scout roster
        </Button>
      </Box>
    ) : null}
    {restFailed ? (
      <Box data-testid="finalization-roster-rest-error">
        <ErrorNote message="Some Scout roster pages could not be loaded, so some Scout names may be incomplete." />
        <Button size="small" onClick={onRetryRest} data-testid="finalization-roster-rest-retry">
          Retry remaining Scouts
        </Button>
      </Box>
    ) : null}
  </>
);

function useApprovalPlans(
  preview: Preview,
  returnDrafts: Map<string, ReturnDraft>,
  roundingDrafts: Map<string, string>,
  cash: CashDraft,
  productNames: ReadonlyMap<string, string>,
  scoutNames: ReadonlyMap<string, string>,
) {
  const returns = returnPlan(preview.returnLines, returnDrafts, productNames);
  const rounding = roundingPlan(preview.baseAllocations, preview.unassignedCents, roundingDrafts, scoutNames);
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

function answersStillStand(nextVersion: number, answersFor: number, producedHere: number | null): boolean {
  if (nextVersion === answersFor) return true;
  return producedHere === nextVersion;
}

type WriteNotice = 'stale' | 'oversized' | null;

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

function savedPictureOf(result: unknown): Preview {
  const data = (result as { data?: GqlUpdateShowAndSellRoundingDraftMutation } | undefined)?.data;
  return (data?.updateShowAndSellRoundingDraft as Preview | undefined) ?? EMPTY_PICTURE;
}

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

async function reloadAfter(onChanged: () => Promise<unknown>, refetchPreview: () => Promise<unknown>): Promise<void> {
  await refreshQuery(onChanged);
  await refreshQuery(refetchPreview);
}

const WriteNotice: React.FC<{
  notice: WriteNotice;
  eventVersion: number;
  pictureVersion?: number;
  context?: 'approval' | 'reopen';
}> = ({ notice, eventVersion, pictureVersion, context = 'approval' }) => {
  if (notice === 'oversized') return <OversizedWriteNotice />;
  if (notice !== null) return <StaleWriteNotice context={context} />;
  return <PictureStaleNotice pictureVersion={pictureVersion} eventVersion={eventVersion} />;
};

const StaleWriteNotice: React.FC<{ context: 'approval' | 'reopen' }> = ({ context }) => (
  <Alert severity="warning" data-testid="finalization-stale-note">
    {context === 'reopen'
      ? 'This event was updated by someone else while this screen was open. Nothing was saved, and the reopen reason you entered has been cleared. Review the updated event details and re-enter your reason to try again.'
      : 'This event was updated by someone else while this screen was open. Nothing was saved, and your returns, rounding, and cash entries have been cleared. The latest figures are loaded below — please re-enter your answers and try again.'}
  </Alert>
);

const OversizedWriteNotice: React.FC = () => (
  <Alert severity="error" data-testid="finalization-oversized-note">
    This event is too large to save all at once, so nothing was saved. Refreshing the page will not help — try
    reducing its size (such as removing unused stock allocations, correcting or voiding unneeded sales or We Owe
    obligations, or clearing unneeded signups and confirmed work) and try again.
  </Alert>
);

const MovedPictureNotice: React.FC<{ version: number | null }> = ({ version }) => {
  if (version === null) return null;
  return (
    <Alert severity="warning" data-testid="finalization-picture-moved">
      This event changed while this screen was open, so your returns, rounding, and cash entries have been cleared. A
      rounding draft you saved may already be recorded — please review the updated figures above and re-enter your
      answers before approving.
    </Alert>
  );
};

const PictureStaleNotice: React.FC<{ pictureVersion: number | undefined; eventVersion: number }> = ({
  pictureVersion,
  eventVersion,
}) => {
  if (pictureVersion === undefined || pictureVersion >= eventVersion) return null;
  return (
    <Alert severity="warning" data-testid="finalization-picture-stale-note">
      These figures are out of date because the event has changed since they loaded. Reload this page to load the
      latest figures before approving. Any unsaved entries on this form will be cleared.
    </Alert>
  );
};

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

const RoundingTable: React.FC<{
  shares: readonly Share[];
  scoutNames: ReadonlyMap<string, string>;
  unassignedCents: number;
  drafts: ReadonlyMap<string, string>;
  remainingCents: number;
  saving: boolean;
  onDraft: (profileId: string, value: string) => void;
  onSave: () => void;
}> = ({ shares, scoutNames, unassignedCents, drafts, remainingCents, saving, onDraft, onSave }) => {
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
                  scoutName={scoutNames.get(share.profileId) || 'Unknown Scout'}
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
  scoutName: string;
  value: string;
  saving: boolean;
  onDraft: (profileId: string, value: string) => void;
}> = ({ share, scoutName, value, saving, onDraft }) => (
  <TableRow data-testid={`rounding-row-${share.profileId}`}>
    <TableCell data-testid={`rounding-scout-${share.profileId}`}>{scoutName}</TableCell>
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
          'aria-label': `Rounding cents for Scout ${scoutName}`,
        }}
        sx={{ width: 90 }}
      />
    </TableCell>
    <TableCell data-testid={`rounding-total-${share.profileId}`}>{centsLabel(share.amountCents)}</TableCell>
  </TableRow>
);

const ReturnTable: React.FC<{
  lines: Preview['returnLines'];
  productNames: ReadonlyMap<string, string>;
  drafts: ReadonlyMap<string, ReturnDraft>;
  onDraft: (productId: string, draft: ReturnDraft) => void;
}> = ({ lines, productNames, drafts, onDraft }) => {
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
                  productName={productNames.get(line.productId) || 'Unknown product'}
                  draft={drafts.get(line.productId) ?? emptyReturnOf(line, productNames.get(line.productId))}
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
  productName: string;
  draft: ReturnDraft;
  onDraft: (productId: string, draft: ReturnDraft) => void;
}> = ({ line, productName, draft, onDraft }) => (
  <TableRow data-testid={`return-row-${line.productId}`}>
    <TableCell data-testid={`return-product-${line.productId}`}>{productName}</TableCell>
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
          'aria-label': `Units actually returned for ${productName}`,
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
          'aria-label': `Why the returned count differs for ${productName}`,
        }}
        sx={{ width: 220 }}
      />
    </TableCell>
  </TableRow>
);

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
          Expected cash from sales: {centsLabel(expectedCents)}
        </Typography>
        <Typography data-testid="cash-discrepancy">Counted differs by {centsLabel(discrepancyCents)}</Typography>
      </Stack>
      <Stack direction="row" spacing={2} sx={{ pt: 1 }} flexWrap="wrap" useFlexGap>
        <CashField
          testId="cash-actual"
          label="Cash counted ($)"
          value={draft.actual}
          width={190}
          numeric
          onChange={(value) => onDraft({ ...draft, actual: value })}
        />
        <CashField
          testId="cash-adjustment"
          label="Cash adjustment ($)"
          value={draft.adjustment}
          width={190}
          numeric
          onChange={(value) => onDraft({ ...draft, adjustment: value })}
        />
        <CashField
          testId="cash-adjustment-reason"
          label="Reason for adjustment"
          value={draft.adjustmentReason}
          width={240}
          onChange={(value) => onDraft({ ...draft, adjustmentReason: value })}
        />
        <CashField
          testId="cash-explanation"
          label="Explanation for difference"
          value={draft.explanation}
          width={280}
          onChange={(value) => onDraft({ ...draft, explanation: value })}
        />
      </Stack>
      <Typography variant="body2" color="text.secondary" data-testid="cash-guidance">
        Enter amounts in dollars, like 125.50 — counted cash can be up to {centsLabel(MAX_CASH_CENTS)}. An adjustment
        needs its reason, and any difference between counted and expected needs an explanation — both are kept on the
        approved version.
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
    label={label}
    value={value}
    onChange={(input) => onChange(input.target.value)}
    slotProps={{ htmlInput: { 'data-testid': testId, inputMode: numeric ? 'decimal' : undefined } }}
    sx={{ width: { xs: '100%', sm: width } }}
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
    if (outcome === 'ok') {
      onWritten();
      intent.current.reset();
    }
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
        <WriteNotice notice={notice} eventVersion={event.version} context="reopen" />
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
      <VersionDetailCard
        key={`${selected ?? 'none'}#${revision}`}
        event={event}
        selected={selected}
        timezone={timezone}
      />
    </Stack>
  );
};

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
        Choose a version to read exactly what that approval recorded: the pool, the cash count, and who acted.
      </Typography>
    );
  }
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
            Pool {centsLabel(version.wholePoolCents)} · {splitMethodLabel(version.splitMethod)}
          </Typography>
          <VersionCash version={version} />
          <VersionActor version={version} timezone={timezone} />
          <VersionSuspension version={version} timezone={timezone} />
        </Stack>
      </CardContent>
    </Card>
  );
};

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

const VersionCashReason: React.FC<{ version: VersionDetail }> = ({ version }) =>
  version.cash.manualAdjustmentReason ? (
    <Typography color="text.secondary" data-testid={`version-cash-reason-${version.versionNumber}`}>
      Adjustment reason: {version.cash.manualAdjustmentReason}
    </Typography>
  ) : null;

const VersionCashExplanation: React.FC<{ version: VersionDetail }> = ({ version }) =>
  version.cash.discrepancyExplanation ? (
    <Typography color="text.secondary" data-testid={`version-cash-explanation-${version.versionNumber}`}>
      Difference explained: {version.cash.discrepancyExplanation}
    </Typography>
  ) : null;

const VersionActor: React.FC<{ version: VersionDetail; timezone: string }> = ({ version, timezone }) => (
  <Typography color="text.secondary" data-testid={`version-actor-${version.versionNumber}`}>
    Approved by {version.approvedByAccountId} at {formatInstant(version.approvedAt, timezone)}.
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
