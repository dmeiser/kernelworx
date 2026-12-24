import React from 'react';
import { useQuery } from '@apollo/client/react';
import { GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, LIST_SHOW_AND_SELL_FINALIZATIONS } from '../../lib/graphql';
import { approvalIssues, cashPlan, returnPlan, roundingPlan } from '../../lib/finalization';
import type { CashDraft, ReturnDraft } from '../../lib/finalization';
import { SHOW_AND_SELL_PAGE_SIZE } from '../../lib/showSell';
import { refreshQuery } from '../../lib/units';
import { useCompleteConnection } from '../../hooks/useCompleteConnection';
import type { GqlGetShowAndSellFinalizationPreviewQuery, GqlListShowAndSellFinalizationsQuery } from '../../types/graphql-generated';

import { firstError, historyVariables } from './finalizationModel';
import type { Event, Preview, Version } from './finalizationModel';

export function usePreview(event: Event, open: boolean) {
  return useQuery<GqlGetShowAndSellFinalizationPreviewQuery>(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, {
    variables: { showAndSellId: event.showAndSellId },
    skip: !open,
    fetchPolicy: 'network-only',
  });
}

export function useVersionHistory(showAndSellId: string, revision: number) {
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

export function useApprovalPlans(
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
