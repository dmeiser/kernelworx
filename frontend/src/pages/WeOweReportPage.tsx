import React, { useCallback, useMemo, useState } from 'react';
import { useApolloClient, useQuery } from '@apollo/client/react';
import { MenuItem, TextField } from '@mui/material';
import {
  GET_UNIT_CAMPAIGN_CATALOG,
  GET_WE_OWE_OBLIGATION,
  LIST_WE_OWE_OBLIGATION_WATERMARKS,
  LIST_WE_OWE_OBLIGATIONS,
} from '../lib/graphql';
import { abortContext, mapBounded } from '../lib/reportLoader';
import { assertVersionMatch, obligationSource } from '../lib/reportValidation';
import { reportRead, verifyVersionPicture, type ReportRead, type ReportWalkResult } from '../lib/reportScreen';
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

interface WeOweFilterValues {
  status: '' | 'OPEN' | 'CLOSED';
  productId: string;
}

interface WeOweSnapshot {
  obligations: readonly WeOweObligationFact[];
  fulfillments: readonly WeOweFulfillmentFact[];
  generatedAt: string;
  sourceVersions: Record<string, number>;
  baseReport: WeOweReportResult;
}

function weOweReads(unitCampaignId: string): ReportRead[] {
  return [
    reportRead<GqlWeOweObligation>({
      label: 'We Owe obligations',
      query: LIST_WE_OWE_OBLIGATIONS,
      watermarkQuery: LIST_WE_OWE_OBLIGATION_WATERMARKS,
      field: 'weOweObligations',
      variables: { unitCampaignId },
      identity: (row) => `obligation:${row.weOweId}`,
      versions: obligationSource,
    }),
  ];
}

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

function fulfillmentFact(row: GqlWeOweFulfillment): WeOweFulfillmentFact {
  return { fulfillmentId: row.fulfillmentId, weOweId: row.weOweId, quantity: row.quantity, source: row.source };
}

function extractFulfillments(
  weOweId: string,
  expectedVersion: number,
  detail: GqlGetWeOweObligationQuery['weOweObligation'] | undefined,
): WeOweFulfillmentFact[] {
  assertVersionMatch(`obligation:${weOweId}`, expectedVersion, detail?.obligation.version);
  return (detail?.fulfillments ?? []).map(fulfillmentFact);
}

async function readFulfillmentHistory(
  client: ReturnType<typeof useApolloClient>,
  weOweId: string,
  expectedVersion: number,
  signal: AbortSignal,
): Promise<WeOweFulfillmentFact[]> {
  const { data, error } = await client.query<GqlGetWeOweObligationQuery>({
    query: GET_WE_OWE_OBLIGATION,
    variables: { weOweId },
    fetchPolicy: 'no-cache',
    context: abortContext(signal),
  });
  if (error) throw error;
  return extractFulfillments(weOweId, expectedVersion, data?.weOweObligation);
}

async function readFulfillments(
  client: ReturnType<typeof useApolloClient>,
  obligations: readonly WeOweObligationFact[],
  versions: Readonly<Record<string, number>>,
  signal: AbortSignal,
): Promise<WeOweFulfillmentFact[]> {
  return mapBounded(
    obligations.filter((obligation) => obligation.fulfilledQty > 0),
    async (obligation) => readFulfillmentHistory(client, obligation.weOweId, versions[`obligation:${obligation.weOweId}`], signal),
    { signal },
  );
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
    async (walk: ReportWalkResult, generatedAt: string, signal: AbortSignal): Promise<WeOweSnapshot> => {
      const obligations = (walk.reads[0].rows as readonly GqlWeOweObligation[]).map(obligationFact);
      const fulfillments = await readFulfillments(client, obligations, walk.versions, signal);
      await verifyVersionPicture(client, reads, walk.versions, { scope: { unitCampaignId }, signal });
      const baseReport = assembleWeOweReport(
        { unitCampaignId, obligations, fulfillments },
        { filters: [], generatedAt, sourceVersions: walk.versions },
      );
      return { obligations, fulfillments, generatedAt, sourceVersions: walk.versions, baseReport };
    },
    [client, reads, unitCampaignId],
  );

  const screen = useReportScreen<WeOweSnapshot>({
    client,
    scope: { unitCampaignId },
    reads,
    walkKey: unitCampaignId,
    assemble,
  });

  const snapshot = screen.state.report;
  const report = useMemo<WeOweReportResult | undefined>(() => {
    if (snapshot === undefined) return undefined;
    if (filter.status === '' && filter.productId === '') return snapshot.baseReport;
    return assembleWeOweReport(
      {
        unitCampaignId,
        obligations: snapshot.obligations,
        fulfillments: snapshot.fulfillments,
        filter: assemblerFilter(filter),
      },
      {
        filters: filterLabels(filter),
        generatedAt: snapshot.generatedAt,
        sourceVersions: snapshot.sourceVersions,
      },
    );
  }, [filter, snapshot, unitCampaignId]);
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

function assemblerFilter(filter: WeOweFilterValues): WeOweReportFilter {
  return {
    ...(filter.status === '' ? {} : { status: filter.status }),
    ...(filter.productId === '' ? {} : { productId: filter.productId }),
  };
}

function filterLabels(filter: WeOweFilterValues): string[] {
  const labels: string[] = [];
  if (filter.status !== '') labels.push(`state ${filter.status === 'OPEN' ? 'still owed' : 'closed'}`);
  if (filter.productId !== '') labels.push(`product ${filter.productId}`);
  return labels;
}

function screenSections(report: WeOweReportResult): readonly ReportScreenSection[] {
  return [
    { testId: 'weowe', caption: 'We Owe obligations', table: report.table },
    { testId: 'weowe-products', caption: 'Still owed, by product', table: report.productTotals },
  ];
}

type WeOweReportFilter = NonNullable<Parameters<typeof assembleWeOweReport>[0]['filter']>;
