import React, { useState } from 'react';
import { useMutation, useQuery } from '@apollo/client/react';
import { Stack } from '@mui/material';
import { FINALIZE_SHOW_AND_SELL, GET_UNIT_CAMPAIGN_CATALOG, LIST_UNIT_CAMPAIGN_ROSTER, UPDATE_SHOW_AND_SELL_ROUNDING_DRAFT } from '../../lib/graphql';
import type { CashDraft, ReturnDraft } from '../../lib/finalization';
import { UNIT_PAGE_SIZE, createWriteIntent } from '../../lib/units';
import { ErrorNote } from '../ErrorAlert';
import { useCompleteConnection } from '../../hooks/useCompleteConnection';
import type { GqlFinalizeShowAndSellMutation, GqlFinalizeShowAndSellMutationVariables, GqlGetUnitCampaignCatalogQuery, GqlListUnitCampaignRosterQuery, GqlUnitCampaignMembershipFieldsFragment } from '../../types/graphql-generated';

import { answersStillStand, anyTrue, approvedVersionOf, clearAnswers, reloadAfter, savedPictureOf, write } from './finalizationModel';
import type { Event, Preview, VersionDetail, WriteNoticeState } from './finalizationModel';
import { useApprovalPlans } from './useFinalizationQueries';
import { ApproveButton, ApprovedNotice, IssueList, LookupStatusNotes, MovedPictureNotice, PreviewSummary, WriteNotice } from './FinalizationApprovalNotices';
import { CashForm, ReturnTable, RoundingTable } from './FinalizationEntryTables';

export const ApprovalForm: React.FC<{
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
  const [notice, setNotice] = useState<WriteNoticeState>(null);
  const [approved, setApproved] = useState<VersionDetail | null>(null);
  const [approvalCompleted, setApprovalCompleted] = useState(false);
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
  const writeBusy = roundingSaving || approving || approvalCompleted;
  const approveBlocked = isApproveBlocked({
    writeBusy,
    blockerCount: plans.blockers.length,
    pictureIsStale,
  });
  const shownMovedPicture = shownPictureMoved(notice, pictureMoved);

  const finalizeOutcome = async (outcome: 'ok' | 'stale' | 'oversized' | 'failed'): Promise<void> => {
    if (outcome === 'ok') {
      onWritten();
      intent.current.reset();
    }
    if (outcome === 'stale') clearAnswers({ setReturnDrafts, setRoundingDrafts, setCash });
    await reloadAfter(onChanged, refetchPreview);
    if (outcome === 'stale') setPictureMoved(null);
  };

  const draftSaveError = (): string | null => {
    if (pictureIsStale) return 'These figures are out of date. Reload the latest figures before saving a rounding draft.';
    return plans.rounding.error;
  };

  const saveDraft = async (): Promise<void> => {
    if (writeBusy) return;
    setPictureMoved(null);
    const problem = draftSaveError();
    if (problem !== null) {
      setError(problem);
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
    await finalizeOutcome(outcome);
  };

  const adoptSavedPicture = (saved: Preview | null, conditionedOn: number): void => {
    if (saved === null) throw new Error('Could not save the rounding draft.');
    if (saved.eventVersion === conditionedOn + 1) {
      producedHere.current = saved.eventVersion;
    } else if (saved.eventVersion !== conditionedOn) {
      clearAnswers({ setReturnDrafts, setRoundingDrafts, setCash });
      answersFor.current = saved.eventVersion;
      setPictureMoved(saved.eventVersion);
    }
    setPicture(saved);
  };

  const approve = async (): Promise<void> => {
    if (writeBusy) return;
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
      (result) => {
        setApprovalCompleted(true);
        setApproved(approvedVersionOf(result));
      },
    );
    await finalizeOutcome(outcome);
  };

  return (
    <Stack spacing={2}>
      <PreviewSummary preview={picture} />
      <IssueList issues={plans.blockers} />
      <WriteNotice notice={notice} eventVersion={event.version} pictureVersion={picture.eventVersion} />
      <MovedPictureNotice version={shownMovedPicture} />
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
        disabled={writeBusy}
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
        blocked={approveBlocked}
        onApprove={() => void approve()}
      />
    </Stack>
  );
};

function isApproveBlocked(state: {
  writeBusy: boolean;
  blockerCount: number;
  pictureIsStale: boolean;
}): boolean {
  return state.writeBusy || state.blockerCount > 0 || state.pictureIsStale;
}

function shownPictureMoved(notice: WriteNoticeState, pictureMoved: number | null): number | null {
  return notice === 'stale' ? null : pictureMoved;
}
