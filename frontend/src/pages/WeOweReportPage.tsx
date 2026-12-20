/**
 * The We Owe report (checklist §7.4.1, OWE-06–OWE-08).
 *
 * What an admin owes the Scouts' stock, by buyer and by event, with the split that
 * matters when the Council settles up: what its own stock covered and what it had
 * to buy elsewhere (OWE-07). The lines and the per-product roll-up are the
 * assembler's, so the screen, the CSV, the workbook and the print all add up the
 * same way.
 *
 * The fulfillment history is read per obligation because that is the only surface
 * the API offers for it (`weOweObligation`), and a bulk We Owe fulfillment read is
 * exactly the kind of cross-tenant surface the schema has refused. The obligations
 * are walked first, so the detail reads are addressed only at obligations this
 * caller is entitled to see, and a cancel stops them mid-list.
 */

import React, { useCallback, useMemo, useState } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { MenuItem, TextField } from '@mui/material';
import { GET_UNIT_CAMPAIGN_CATALOG, GET_WE_OWE_OBLIGATION, LIST_WE_OWE_OBLIGATIONS } from '../lib/graphql';
import { abortContext, mapBounded } from '../lib/reportLoader';
import { obligationSource } from '../lib/reportValidation';
import { reportRead, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
import {
  assembleWeOweReport,
  type WeOweFulfillmentFact,
  type WeOweObligationFact,
  type WeOweReportResult,
} from '../lib/weOweReport';
import { useReportScreen } from '../hooks/useReportScreen';
import { ReportScreenView, type ReportScreenSection } from '../components/ReportScreenView';
import { ReportAccessGate } from '../components/ReportAccessGate';
import { useReportParams } from '../lib/reportScope';
import { SHOW_SELL_BASE } from '../lib/units';
import type {
  GqlGetUnitCampaignCatalogQuery,
  GqlGetWeOweObligationQuery,
  GqlWeOweFulfillment,
  GqlWeOweObligation,
} from '../types/graphql-generated';

/** What the screen can filter by; the walk stays scope-complete and the assembler applies it. */
interface WeOweFilterValues {
  /** `''` means every state; the assembler's own OPEN/CLOSED states are derived, not stored. */
  status: '' | 'OPEN' | 'CLOSED';
  /** `''` means every product. */
  productId: string;
}

/** The obligations read: the whole scope, because a report whose totals were filtered server-side cannot say what it left out. */
function weOweReads(unitCampaignId: string): ReportRead[] {
  return [
    reportRead<GqlWeOweObligation>({
      label: 'We Owe obligations',
      query: LIST_WE_OWE_OBLIGATIONS,
      field: 'weOweObligations',
      variables: { unitCampaignId },
      identity: (row) => `obligation:${row.weOweId}`,
      versions: obligationSource,
    }),
  ];
}

/** One obligation as the assembler reads it. */
function obligationFact(row: GqlWeOweObligation): WeOweObligationFact {
  return {
    weOweId: row.weOweId,
    unitCampaignId: row.unitCampaignId,
    showAndSellId: row.showAndSellId,
    saleId: row.saleId,
    lineItemId: row.lineItemId,
    buyerName: row.buyerName,
    productId: row.productId,
    productNameSnapshot: row.productNameSnapshot,
    originalQty: row.originalQty,
    fulfilledQty: row.fulfilledQty,
    cancelledQty: row.cancelledQty,
    reservedQty: row.reservedQty,
    valueCentsSnapshot: row.valueCentsSnapshot,
    closeReason: row.closeReason,
  };
}

/** One fulfillment as the assembler reads it. */
function fulfillmentFact(row: GqlWeOweFulfillment): WeOweFulfillmentFact {
  return { fulfillmentId: row.fulfillmentId, weOweId: row.weOweId, quantity: row.quantity, source: row.source };
}

/** One obligation's fulfillment history, or the error that stopped the report. */
async function readFulfillmentHistory(
  client: ReturnType<typeof useApolloClient>,
  weOweId: string,
  signal: AbortSignal,
): Promise<WeOweFulfillmentFact[]> {
  const { data, error } = await client.query<GqlGetWeOweObligationQuery>({
    query: GET_WE_OWE_OBLIGATION,
    variables: { weOweId },
    fetchPolicy: 'no-cache',
    context: abortContext(signal),
  });
  if (error) throw error;
  return (data?.weOweObligation?.fulfillments ?? []).map(fulfillmentFact);
}

/**
 * The fulfillment history of every obligation in the walked set.
 *
 * One read per obligation, in obligation order, with the walk's signal: the list is
 * the caller's own, and a cancel half-way through leaves the report unfinished rather than half-answered.
 */
async function readFulfillments(
  client: ReturnType<typeof useApolloClient>,
  obligations: readonly WeOweObligationFact[],
  signal: AbortSignal,
): Promise<WeOweFulfillmentFact[]> {
  return mapBounded(obligations, async (obligation) => readFulfillmentHistory(client, obligation.weOweId, signal), {
    signal,
  });
}

export const WeOweReportPage: React.FC = () => {
  const { unitId, unitCampaignId } = useReportParams();
  return (
    <ReportAccessGate unitCampaignId={unitCampaignId} unitId={unitId}>
      {(campaign) => (
        <WeOweReportBody unitId={unitId} unitCampaignId={unitCampaignId} campaignName={campaign.campaignName} />
      )}
    </ReportAccessGate>
  );
};

/** The report itself, once the campaign behind it is known to be the caller's. */
const WeOweReportBody: React.FC<{ unitId: string; unitCampaignId: string; campaignName: string }> = ({
  unitId,
  unitCampaignId,
  campaignName,
}) => {
  const client = useApolloClient();
  const [filter, setFilter] = useState<WeOweFilterValues>({ status: '', productId: '' });

  const catalogQuery = useQuery<GqlGetUnitCampaignCatalogQuery>(GET_UNIT_CAMPAIGN_CATALOG, {
    variables: { unitCampaignId },
    fetchPolicy: 'no-cache',
  });
  const products = catalogQuery.data?.unitCampaignCatalog?.products ?? [];
  const reads = useMemo(() => weOweReads(unitCampaignId), [unitCampaignId]);
  const assemble = useCallback(
    async (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal): Promise<WeOweReportResult> => {
      const obligations = (walk.reads[0].rows as readonly GqlWeOweObligation[]).map(obligationFact);
      const fulfillments = await readFulfillments(client, obligations, signal);
      return assembleWeOweReport(
        { unitCampaignId, obligations, fulfillments, filter: assemblerFilter(filter) },
        { filters: filterLabels(filter), generatedAt, sourceVersions: walk.versions },
      );
    },
    [client, filter, unitCampaignId],
  );

  const screen = useReportScreen<WeOweReportResult>({
    client,
    scope: { unitCampaignId },
    reads,
    walkKey: `${unitCampaignId}|${filter.status}|${filter.productId}`,
    assemble,
  });

  const report = screen.state.report;
  return (
    <ReportScreenView<WeOweReportResult>
      title="We Owe"
      subtitle={`${campaignName} — what is still owed, what covers it, and what came from outside`}
      backTo={{ to: `${SHOW_SELL_BASE}/units/${unitId}/campaigns/${unitCampaignId}?tab=reports`, label: 'Campaign' }}
      filters={<WeOweFilters value={filter} products={products} onChange={setFilter} />}
      offered={['csv', 'xlsx', 'print']}
      load={screen.state}
      onRetry={screen.reload}
      onCancel={screen.cancel}
      report={report}
      versions={screen.state.versions}
      headerOf={(value) => value.header}
      envelopeOf={(value) => value}
      sectionsOf={screenSections}
    />
  );
};

/** The two filters this report offers, both read from the campaign's own records. */
const WeOweFilters: React.FC<{
  value: WeOweFilterValues;
  products: readonly { productId: string; productName: string }[];
  onChange: (value: WeOweFilterValues) => void;
}> = ({ value, products, onChange }) => (
  <>
    <TextField
      select
      label="State"
      value={value.status}
      onChange={(event) => onChange({ ...value, status: event.target.value as WeOweFilterValues['status'] })}
      sx={{ minWidth: 160 }}
    >
      <MenuItem value="">All obligations</MenuItem>
      <MenuItem value="OPEN">Still owed</MenuItem>
      <MenuItem value="CLOSED">Closed</MenuItem>
    </TextField>
    <TextField
      select
      label="Product"
      value={value.productId}
      onChange={(event) => onChange({ ...value, productId: event.target.value })}
      sx={{ minWidth: 200 }}
    >
      <MenuItem value="">All products</MenuItem>
      {products.map((product) => (
        <MenuItem key={product.productId} value={product.productId}>
          {product.productName}
        </MenuItem>
      ))}
    </TextField>
  </>
);

/** The assembler's filter for what the screen is showing; an unset filter is left out, not emptied. */
function assemblerFilter(filter: WeOweFilterValues): WeOweReportFilter {
  return {
    ...(filter.status === '' ? {} : { status: filter.status }),
    ...(filter.productId === '' ? {} : { productId: filter.productId }),
  };
}

/** The filter line the report prints, so the file says what the screen was showing. */
function filterLabels(filter: WeOweFilterValues): string[] {
  const labels: string[] = [];
  if (filter.status !== '') labels.push(`state ${filter.status === 'OPEN' ? 'still owed' : 'closed'}`);
  if (filter.productId !== '') labels.push(`product ${filter.productId}`);
  return labels;
}

/** The tables the report has: the lines, then the per-product roll-up. */
function screenSections(report: WeOweReportResult): readonly ReportScreenSection[] {
  return [
    { testId: 'weowe', caption: 'We Owe obligations', table: report.table },
    { testId: 'weowe-products', caption: 'Still owed, by product', table: report.productTotals },
  ];
}

/** What the assembler's `filter` field takes. */
type WeOweReportFilter = NonNullable<Parameters<typeof assembleWeOweReport>[0]['filter']>;
