/**
 * The Show & Sell report screen (checklist §7.4.2, EVT-R-01, SPLIT-06/07, §5.16).
 *
 * The named checks here are **historical selection** and **output reconciliation**:
 *
 * - The screen offers two answers about one event — the operational picture from live
 *   records, and one approved finalization version from the rows that version froze —
 *   and the reader chooses. Choosing must change which records are read, not merely
 *   which label is printed.
 * - Every figure on the screen is the assembler's, read back against the assembler run
 *   on the same fixtures.
 * - A version's report never counts a live sale, and a live report never counts a
 *   frozen one. A voided or corrected sale is the difference the checks point at.
 * - Shares carry their credit state: the operational report's are pending, and a
 *   version's approved total excludes the suspended rows printed beside them.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { configure, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MockedProvider } from '@apollo/client/testing/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ShowSellReportPage } from '../src/pages/ShowSellReportPage';
import { UnitCampaignWorkspacePage } from '../src/pages/UnitCampaignWorkspacePage';
import {
  GET_SHOW_AND_SELL,
  GET_SHOW_AND_SELL_FINALIZATION,
  GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
  GET_UNIT_CAMPAIGN,
  LIST_EVENT_INVENTORY_ALLOCATIONS,
  LIST_UNIT_CAMPAIGN_ROSTER,
  LIST_FINALIZATION_CREDITS,
  LIST_FINALIZATION_RETURN_LINES,
  LIST_FINALIZATION_SALE_SNAPSHOTS,
  LIST_FINALIZATION_WORK_SNAPSHOTS,
  LIST_SHOW_AND_SELL_FINALIZATIONS,
  LIST_SHOW_AND_SELL_SALES,
  LIST_SHOW_AND_SELL_SIGNUPS,
} from '../src/lib/graphql';
import {
  assembleCurrentShowAndSellReport,
  assembleHistoricalShowAndSellReport,
  type CurrentShowAndSellInput,
  type HistoricalShowAndSellInput,
} from '../src/lib/showSellReport';
import { formatCell, type ReportTable } from '../src/lib/reportModel';
import { REPORT_DEFAULT_PAGE_SIZE } from '../src/lib/reportLoader';
import { campaignFixture, membershipFixture } from './helpers/unitFixtures';


const UNIT_ID = 'UNIT-3149';
const CAMPAIGN_ID = 'UNITCAMP-fall';
const EVENT_ID = 'SS-fall';
const PAGE = { limit: REPORT_DEFAULT_PAGE_SIZE };

configure({ asyncUtilTimeout: 15000 });

beforeEach(() => {
  vi.stubGlobal('crypto', { randomUUID: () => 'test-idem' });
});

function connection(field: string, items: readonly unknown[], nextCursor: string | null = null) {
  return { [field]: { items, pageInfo: { endCursor: nextCursor, hasNextPage: nextCursor !== null } } };
}

function read(query: unknown, variables: Record<string, unknown>, data: unknown) {
  return { request: { query, variables }, result: { data } };
}

// ---------------------------------------------------------------------------
// Fixtures. The GraphQL-shaped rows the server answers with, and the assembler's
// input built beside them — independently wired, because a screen-to-assembler
// check is worthless if both sides read the same object.
// ---------------------------------------------------------------------------

const DEVON = 'PROFILE#devon';
const IVO = 'PROFILE#ivo';

const eventRow = {
  __typename: 'ShowAndSellAdmin',
  showAndSellId: EVENT_ID,
  unitId: UNIT_ID,
  unitCampaignId: CAMPAIGN_ID,
  locationName: 'Firehouse',
  address: null,
  startAt: '2026-03-07T18:00:00Z',
  endAt: '2026-03-07T21:00:00Z',
  status: 'ENDED',
  splitMethod: 'TIME_WORKED',
  weOweEnabled: true,
  productIds: ['PROD#corn'],
  allocations: [],
  slots: [],
  version: 4,
  createdAt: '2026-03-01T15:00:00Z',
  updatedAt: '2026-03-07T18:00:00Z',
  createdByAccountId: 'account#admin',
  updatedByAccountId: 'account#admin',
  cancelledByAccountId: null,
  cancelledAt: null,
  cancellationReason: null,
};

const line = (lineItemId: string, subtotalCents: number, immediateQty: number, weOweQty = 0) => ({
  __typename: 'ShowAndSellSaleLine',
  lineItemId,
  productId: 'PROD#corn',
  productNameSnapshot: 'Pop corn',
  unitPriceCentsSnapshot: subtotalCents / (immediateQty + weOweQty),
  immediateQty,
  weOweQty,
  subtotalCents,
});

const payment = { __typename: 'SalePaymentSnapshot', methodCode: 'CASH', displayName: 'Cash', otherDetails: null };

const saleRow = (saleId: string, totalCents: number, status: string, revision: number) => ({
  __typename: 'ShowAndSellSale',
  saleId,
  showAndSellId: EVENT_ID,
  unitId: UNIT_ID,
  unitCampaignId: CAMPAIGN_ID,
  saleAt: `2026-03-07T19:0${revision}:00Z`,
  enteredByAccountId: 'account#seller',
  buyerName: 'Rosa Buyer',
  buyerPhone: null,
  buyerEmail: null,
  lineItems: [line(`${saleId}-1`, totalCents, totalCents / 5000)],
  totalCents,
  paymentMethodSnapshot: payment,
  revision,
  status,
  createdAt: '2026-03-07T19:00:00Z',
  updatedAt: '2026-03-07T19:00:00Z',
  expectedCashCents: totalCents,
});

const signupRow = (profileId: string, actualMinutes: number, confirmedByAccountId: string | null) => ({
  __typename: 'ShowAndSellSignup',
  showAndSellId: EVENT_ID,
  slotId: 'SLOT-evening',
  profileId,
  unitCampaignId: CAMPAIGN_ID,
  campaignId: 'CAMPAIGN#pack',
  status: 'ACTIVE',
  actualMinutes,
  signedUpByAccountId: 'account#scout',
  confirmedByAccountId,
  confirmedAt: confirmedByAccountId === null ? null : '2026-03-07T20:00:00Z',
  version: 2,
  createdAt: '2026-03-07T18:30:00Z',
  updatedAt: '2026-03-07T20:00:00Z',
});

const allocationRow = {
  __typename: 'ShowAndSellAllocation',
  unitCampaignId: CAMPAIGN_ID,
  productId: 'PROD#corn',
  showAndSellId: EVENT_ID,
  startAt: '2026-03-07T18:00:00Z',
  endAt: '2026-03-07T21:00:00Z',
  status: 'ACTIVE',
  allocatedQty: 10,
  soldQty: 3,
  releasedQty: 0,
  remainingQty: 7,
  version: 2,
  createdAt: '2026-03-01T15:00:00Z',
  updatedAt: '2026-03-07T18:00:00Z',
};

const liveSales = [saleRow('SALE-1', 10000, 'ACTIVE', 1), saleRow('SALE-2', 5000, 'ACTIVE', 2)];
const liveSignups = [signupRow(DEVON, 90, 'account#admin'), signupRow(IVO, 30, 'account#admin'), signupRow('PROFILE#idle', 60, null)];

/** The live reads, with the sales connection split over two pages. */
function liveReadMocks(event = eventRow) {
  return [
    read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
    read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: event }),
    read(LIST_SHOW_AND_SELL_SALES, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSales', [liveSales[0]], 'sales-2')),
    read(LIST_SHOW_AND_SELL_SALES, { showAndSellId: EVENT_ID, status: undefined, page: { ...PAGE, cursor: 'sales-2' } }, connection('showAndSellSales', [liveSales[1], saleRow('SALE-3', 2000, 'VOIDED', 3)])),
    read(LIST_SHOW_AND_SELL_SIGNUPS, { showAndSellId: EVENT_ID, status: undefined, page: PAGE }, connection('showAndSellSignups', liveSignups)),
    read(LIST_EVENT_INVENTORY_ALLOCATIONS, { unitCampaignId: CAMPAIGN_ID, showAndSellId: EVENT_ID, page: PAGE }, connection('eventInventoryAllocations', [allocationRow])),
    read(
      GET_SHOW_AND_SELL_FINALIZATION_PREVIEW,
      { showAndSellId: EVENT_ID },
      {
        showAndSellFinalizationPreview: {
          __typename: 'FinalizationPreview',
          wholePoolCents: 15000,
          unassignedCents: 0,
          eventVersion: 4,
          baseAllocations: [
            { __typename: 'FinalizationBaseAllocation', profileId: DEVON, campaignId: 'CAMPAIGN#pack', actualMinutes: 90, baseAmountCents: 11250, roundingCreditCents: 0, amountCents: 11250 },
            { __typename: 'FinalizationBaseAllocation', profileId: IVO, campaignId: 'CAMPAIGN#pack', actualMinutes: 30, baseAmountCents: 3750, roundingCreditCents: 0, amountCents: 3750 },
          ],
          returnLines: [],
          cashPreview: { __typename: 'FinalizationCashPreview', calculatedExpectedCents: 15000 },
          issues: [],
        },
      },
    ),
    read(
      LIST_SHOW_AND_SELL_FINALIZATIONS,
      { showAndSellId: EVENT_ID, page: { limit: 50 } },
      connection('showAndSellFinalizations', [
        { __typename: 'ShowAndSellFinalizationSummary', finalizationId: 'FINAL#1', versionNumber: 1, status: 'APPROVED', approvedAt: '2026-03-08T15:00:00Z', previousFinalizationId: null },
      ]),
    ),
  ];
}

const finalizationRow = {
  __typename: 'ShowAndSellFinalization',
  finalizationId: 'FINAL#1',
  showAndSellId: EVENT_ID,
  unitCampaignId: CAMPAIGN_ID,
  versionNumber: 1,
  status: 'APPROVED',
  wholePoolCents: 12000,
  splitMethod: 'TIME_WORKED',
  previousFinalizationId: null,
  approvedByAccountId: 'account#admin',
  approvedAt: '2026-03-08T15:00:00Z',
  suspendedByAccountId: null,
  suspendedAt: null,
  suspensionReason: null,
  sourceEventVersion: 4,
  cash: {
    __typename: 'ShowAndSellCashReconciliation',
    calculatedExpectedCents: 12000,
    manualAdjustmentCents: 0,
    manualAdjustmentReason: null,
    adjustedExpectedCents: 12000,
    actualCashCents: 11900,
    discrepancyCents: -100,
    discrepancyExplanation: 'Short by a dollar.',
  },
};

const frozenSaleRow = {
  __typename: 'FinalizationSaleSnapshot',
  finalizationId: 'FINAL#1',
  saleId: 'SALE-9',
  saleAt: '2026-03-07T19:30:00Z',
  buyerName: 'Ivo Buyer',
  buyerPhone: null,
  buyerEmail: null,
  totalCents: 8000,
  paymentMethodSnapshot: payment,
  lineItems: [line('SALE-9-1', 8000, 1)],
  revision: 1,
};

const frozenWorkRow = { __typename: 'FinalizationWorkSnapshot', finalizationId: 'FINAL#1', slotId: 'SLOT-evening', profileId: DEVON, campaignId: 'CAMPAIGN#pack', actualMinutes: 90, sourceSignupVersion: 2 };

const returnRow = {
  __typename: 'ReturnReconciliationLine',
  finalizationId: 'FINAL#1',
  productId: 'PROD#corn',
  allocatedQty: 10,
  expectedQty: 7,
  actualQty: 6,
  varianceQty: -1,
  netStockEffectQty: -1,
  reconciliationMovementId: null,
  reason: null,
};

const creditRows = [
  { __typename: 'ScoutSalesAllocation', allocationId: 'ALLOC-1', finalizationId: 'FINAL#1', profileId: DEVON, campaignId: 'CAMPAIGN#pack', actualMinutes: 90, baseAmountCents: 5000, roundingCreditCents: 0, amountCents: 5000, status: 'APPROVED' },
  { __typename: 'ScoutSalesAllocation', allocationId: 'ALLOC-2', finalizationId: 'FINAL#1', profileId: IVO, campaignId: 'CAMPAIGN#pack', actualMinutes: 30, baseAmountCents: 1200, roundingCreditCents: 0, amountCents: 1200, status: 'SUSPENDED' },
];

/** Every read a version's report makes: the four collections, then the version record. */
function historicalReadMocks(overrides: { saleRows?: readonly unknown[] } = {}) {
  return [
    read(LIST_FINALIZATION_SALE_SNAPSHOTS, { showAndSellId: EVENT_ID, finalizationId: 'FINAL#1', page: PAGE }, connection('showAndSellFinalizationSaleSnapshots', overrides.saleRows ?? [frozenSaleRow])),
    read(LIST_FINALIZATION_WORK_SNAPSHOTS, { showAndSellId: EVENT_ID, finalizationId: 'FINAL#1', page: PAGE }, connection('showAndSellFinalizationWorkSnapshots', [frozenWorkRow])),
    read(LIST_FINALIZATION_RETURN_LINES, { showAndSellId: EVENT_ID, finalizationId: 'FINAL#1', page: PAGE }, connection('showAndSellFinalizationReturnLines', [returnRow])),
    read(LIST_FINALIZATION_CREDITS, { showAndSellId: EVENT_ID, finalizationId: 'FINAL#1', page: PAGE }, connection('showAndSellFinalizationCredits', creditRows)),
    read(GET_SHOW_AND_SELL_FINALIZATION, { showAndSellId: EVENT_ID, finalizationId: 'FINAL#1' }, { showAndSellFinalization: finalizationRow }),
  ];
}

function renderReport(mocks: unknown[], route = `/units/${UNIT_ID}/campaigns/${CAMPAIGN_ID}/show-sell/${EVENT_ID}/report`) {
  render(
    <MockedProvider mocks={mocks as never}>
      <MemoryRouter initialEntries={[route]}>
        <Routes>
          <Route path="/units/:unitId/campaigns/:unitCampaignId/show-sell/:showAndSellId/report" element={<ShowSellReportPage />} />
          <Route path="/show-sell/units/:unitId/campaigns/:unitCampaignId" element={<UnitCampaignWorkspacePage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

/** The same fixtures through the assembler, which is the other half of a parity check. */
function currentAssemblerInput(): CurrentShowAndSellInput {
  return {
    event: {
      showAndSellId: EVENT_ID,
      unitCampaignId: CAMPAIGN_ID,
      locationName: 'Firehouse',
      address: null,
      startAt: eventRow.startAt,
      endAt: eventRow.endAt,
      status: eventRow.status,
      splitMethod: eventRow.splitMethod,
      weOweEnabled: true,
      version: 4,
    },
    sales: [
      { saleId: 'SALE-1', showAndSellId: EVENT_ID, saleAt: liveSales[0].saleAt, buyerName: 'Rosa Buyer', paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash', otherDetails: null }, totalCents: 10000, status: 'ACTIVE', lineItems: [{ lineItemId: 'SALE-1-1', productId: 'PROD#corn', productNameSnapshot: 'Pop corn', unitPriceCentsSnapshot: 5000, immediateQty: 2, weOweQty: 0, subtotalCents: 10000 }] },
      { saleId: 'SALE-2', showAndSellId: EVENT_ID, saleAt: liveSales[1].saleAt, buyerName: 'Rosa Buyer', paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash', otherDetails: null }, totalCents: 5000, status: 'ACTIVE', lineItems: [{ lineItemId: 'SALE-2-1', productId: 'PROD#corn', productNameSnapshot: 'Pop corn', unitPriceCentsSnapshot: 5000, immediateQty: 1, weOweQty: 0, subtotalCents: 5000 }] },
      { saleId: 'SALE-3', showAndSellId: EVENT_ID, saleAt: '2026-03-07T19:03:00Z', buyerName: 'Rosa Buyer', paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash', otherDetails: null }, totalCents: 2000, status: 'VOIDED', lineItems: [{ lineItemId: 'SALE-3-1', productId: 'PROD#corn', productNameSnapshot: 'Pop corn', unitPriceCentsSnapshot: 5000, immediateQty: 1, weOweQty: 0, subtotalCents: 2000 }] },
    ],
    signups: [
      { showAndSellId: EVENT_ID, slotId: 'SLOT-evening', profileId: DEVON, campaignId: 'CAMPAIGN#pack', status: 'ACTIVE', actualMinutes: 90, confirmedByAccountId: 'account#admin' },
      { showAndSellId: EVENT_ID, slotId: 'SLOT-evening', profileId: IVO, campaignId: 'CAMPAIGN#pack', status: 'ACTIVE', actualMinutes: 30, confirmedByAccountId: 'account#admin' },
      { showAndSellId: EVENT_ID, slotId: 'SLOT-evening', profileId: 'PROFILE#idle', campaignId: 'CAMPAIGN#pack', status: 'ACTIVE', actualMinutes: 60, confirmedByAccountId: null },
    ],
    allocations: [{ productId: 'PROD#corn', showAndSellId: EVENT_ID, status: 'ACTIVE', allocatedQty: 10, soldQty: 3, releasedQty: 0, remainingQty: 7 }],
    roundingCredits: [{ profileId: DEVON, roundingCreditCents: 0 }],
  };
}

function historicalAssemblerInput(): HistoricalShowAndSellInput {
  return {
    event: currentAssemblerInput().event,
    finalization: {
      finalizationId: 'FINAL#1',
      showAndSellId: EVENT_ID,
      versionNumber: 1,
      status: 'APPROVED',
      wholePoolCents: 12000,
      splitMethod: 'TIME_WORKED',
      sourceEventVersion: 4,
      approvedAt: '2026-03-08T15:00:00Z',
      previousFinalizationId: null,
      cash: {
        calculatedExpectedCents: 12000,
        manualAdjustmentCents: 0,
        manualAdjustmentReason: null,
        adjustedExpectedCents: 12000,
        actualCashCents: 11900,
        discrepancyCents: -100,
        discrepancyExplanation: 'Short by a dollar.',
      },
    },
    saleSnapshots: [
      { finalizationId: 'FINAL#1', saleId: 'SALE-9', saleAt: '2026-03-07T19:30:00Z', buyerName: 'Ivo Buyer', paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash', otherDetails: null }, totalCents: 8000, lineItems: [{ lineItemId: 'SALE-9-1', productId: 'PROD#corn', productNameSnapshot: 'Pop corn', unitPriceCentsSnapshot: 8000, immediateQty: 1, weOweQty: 0, subtotalCents: 8000 }] },
    ],
    workSnapshots: [{ finalizationId: 'FINAL#1', slotId: 'SLOT-evening', profileId: DEVON, actualMinutes: 90 }],
    returnLines: [{ finalizationId: 'FINAL#1', productId: 'PROD#corn', allocatedQty: 10, expectedQty: 7, actualQty: 6, varianceQty: -1, netStockEffectQty: -1, reason: null }],
    creditRows: [
      { allocationId: 'ALLOC-1', finalizationId: 'FINAL#1', profileId: DEVON, actualMinutes: 90, baseAmountCents: 5000, roundingCreditCents: 0, amountCents: 5000, status: 'APPROVED' },
      { allocationId: 'ALLOC-2', finalizationId: 'FINAL#1', profileId: IVO, actualMinutes: 30, baseAmountCents: 1200, roundingCreditCents: 0, amountCents: 1200, status: 'SUSPENDED' },
    ],
  };
}

/** Every total and the leading cell of every row of a section, read back against the assembler. */
async function expectParity(value: ReportTable, testId: string): Promise<void> {
  const node = await screen.findByTestId(`${testId}-table`);
  for (const total of value.totals) {
    expect(within(node).getByTestId(`${testId}-total-${total.key}`)).toHaveTextContent(formatCell(total.kind, total.value));
  }
  for (const [index, row] of value.rows.entries()) {
    const first = value.columns[0].key;
    expect(within(node).getByTestId(`${testId}-cell-${first}-${String(index)}`)).toHaveTextContent(String(row[first]));
  }
}

describe('ShowSellReportPage', () => {
  it('shows the operational report, reconciled against the assembler on the same records', async () => {
    renderReport(liveReadMocks());

    const expected = assembleCurrentShowAndSellReport(currentAssemblerInput(), { filters: [], generatedAt: 'unused', sourceVersions: {} });
    await expectParity(expected.sales, 'sales');
    await expectParity(expected.shares, 'shares');
    await expectParity(expected.payments, 'payments');

    // The pool is the live active sales; the voided sale is counted, never pooled.
    expect(screen.getByTestId('summary-cell-wholePoolCents-0')).toHaveTextContent('$150.00');
    expect(screen.getByTestId('summary-cell-voidedSaleCount-0')).toHaveTextContent('1');
    expect(screen.getByTestId('report-csv')).toBeEnabled();
  }, 60000);

  it('returns to the campaign workspace’s Show & Sells tab from the Back link', async () => {
    renderReport([
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      read(GET_SHOW_AND_SELL, { showAndSellId: EVENT_ID }, { showAndSell: eventRow }),
      read(
        LIST_UNIT_CAMPAIGN_ROSTER,
        { unitCampaignId: CAMPAIGN_ID, status: undefined, page: { limit: 100 } },
        connection('unitCampaignRoster', [membershipFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID })]),
      ),
    ]);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('link', { name: 'Campaign' }));

    expect(await screen.findByTestId('show-sell-entry')).toBeInTheDocument();
    expect(screen.getByTestId('tab-show-sell')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('tab-reports')).toHaveAttribute('aria-selected', 'false');
  });

  it('labels the operational shares as pending, and says so in words', async () => {
    renderReport(liveReadMocks());

    const expected = assembleCurrentShowAndSellReport(currentAssemblerInput(), { filters: [], generatedAt: 'unused', sourceVersions: {} });
    const shares = await screen.findByTestId('shares-table');
    expect(within(shares).getByTestId('shares-cell-status-0')).toHaveTextContent(String(expected.shares.rows[0].status));
    expect(screen.getByTestId('report-mode-note')).toHaveTextContent('None of them is approved credit.');
  }, 60000);

  it('reports a selected version only from the rows that version froze', async () => {
    renderReport([...liveReadMocks(), ...historicalReadMocks()]);

    await screen.findByTestId('sales-table');
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'Which report to show' }));
    await user.click(await screen.findByText('Version 1 — APPROVED, approved 2026-03-08T15:00:00Z'));

    const expected = assembleHistoricalShowAndSellReport(historicalAssemblerInput(), { filters: [], generatedAt: 'unused', sourceVersions: {} });
    await expectParity(expected.sales, 'sales');
    const returns = expected.returns;
    if (returns !== null) await expectParity(returns, 'returns');

    // The live sales total $150.00 and was read moments ago; this report answers the
    // version, which froze one sale of $80.00.
    expect(screen.getByTestId('sales-total-lineSubtotalCents')).toHaveTextContent('$80.00');
    expect(screen.getByTestId('summary-cell-wholePoolCents-0')).toHaveTextContent('$120.00');
    expect(screen.getByTestId('report-finalization-select')).toBeInTheDocument();
  }, 60000);

  it('keeps a version’s approved credit apart from the suspended rows printed beside it', async () => {
    renderReport([...liveReadMocks(), ...historicalReadMocks()]);

    await screen.findByTestId('sales-table');
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'Which report to show' }));
    await user.click(await screen.findByText('Version 1 — APPROVED, approved 2026-03-08T15:00:00Z'));

    // Both rows are printed, each with its own state; the summary's approved figure
    // counts only the approved one (SPLIT-07).
    const shares = await screen.findByTestId('shares-table');
    expect(within(shares).getAllByText('APPROVED')).toHaveLength(1);
    expect(within(shares).getAllByText('SUSPENDED')).toHaveLength(1);
    expect(within(shares).getByTestId('shares-total-amountCents')).toHaveTextContent('$62.00');
    expect(screen.getByTestId('summary-cell-approvedCreditCents-0')).toHaveTextContent('$50.00');
  }, 60000);

  it('refuses a frozen row that belongs to a different version, rather than mixing two', async () => {
    const foreign = { ...frozenSaleRow, finalizationId: 'FINAL#0' };
    renderReport([...liveReadMocks(), ...historicalReadMocks({ saleRows: [foreign] })]);

    await screen.findByTestId('sales-table');
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'Which report to show' }));
    await user.click(await screen.findByText('Version 1 — APPROVED, approved 2026-03-08T15:00:00Z'));

    const waiting = await screen.findByTestId('report-waiting');
    await waitFor(() => expect(within(waiting).getByText(/frozen at FINAL#0/i)).toBeInTheDocument());
    expect(screen.getByTestId('report-csv')).toBeDisabled();
  }, 60000);

  it('does not ask a finalized event for a pending picture it cannot compute', async () => {
    renderReport(liveReadMocks({ ...eventRow, status: 'FINALIZED' }));

    expect(await screen.findByTestId('sales-table')).toBeInTheDocument();
    expect(screen.getByTestId('report-mode-note')).toHaveTextContent('This event is FINALIZED, so no pending share is computed');
  }, 60000);

  it('offers a finalization version past the first page of the event’s history', async () => {
    // The version picker is the reader's only way to ask for a historical report, and an
    // event's history is a connection: offering its first 50 rows as if they were the
    // whole history leaves a version that exists but cannot be asked for, with nothing
    // on the screen saying so.
    const base = liveReadMocks().filter((mock) => (mock as { request: { query: unknown } }).request.query !== LIST_SHOW_AND_SELL_FINALIZATIONS);
    const older = { __typename: 'ShowAndSellFinalizationSummary', finalizationId: 'FINAL#1', versionNumber: 1, status: 'APPROVED', approvedAt: '2026-03-08T15:00:00Z', previousFinalizationId: null };
    const newer = { __typename: 'ShowAndSellFinalizationSummary', finalizationId: 'FINAL#2', versionNumber: 2, status: 'APPROVED', approvedAt: '2026-03-09T15:00:00Z', previousFinalizationId: 'FINAL#1' };
    renderReport([
      ...base,
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 50 } }, connection('showAndSellFinalizations', [older], 'final-2')),
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 50, cursor: 'final-2' } }, connection('showAndSellFinalizations', [newer])),
    ]);

    await screen.findByTestId('report-finalization-select');
    await userEvent.setup().click(screen.getByRole('combobox', { name: 'Which report to show' }));

    // The second page arrives after the first, which is the point of following the cursor.
    expect(await screen.findByText('Version 1 — APPROVED, approved 2026-03-08T15:00:00Z')).toBeInTheDocument();
    expect(await screen.findByText('Version 2 — APPROVED, approved 2026-03-09T15:00:00Z')).toBeInTheDocument();

    expect(screen.queryByTestId('report-finalizations-incomplete')).toBeNull();
  }, 60000);

  it('says the version history could not be loaded, rather than offering only the live picture', async () => {
    // A select holding just "Current operational facts" reads as an event that has never
    // been finalized. The history read failed, and that is what the control says.
    const base = liveReadMocks().map((mock) =>
      mock.request.query === LIST_SHOW_AND_SELL_FINALIZATIONS
        ? { request: mock.request, error: new Error('The version history is not answering.') }
        : mock,
    );
    renderReport(base);

    await screen.findByTestId('sales-table');
    await userEvent.setup().click(screen.getByRole('combobox', { name: 'Which report to show' }));

    expect(await screen.findByTestId('report-finalizations-incomplete')).toHaveTextContent(
      'The version history could not be loaded',
    );
  }, 60000);

  it('says the version history is loading, rather than offering one choice', async () => {
    // Same shape as the failure: a select holding only "Current operational facts" reads
    // as an event that has never been finalized, when the history read is simply open.
    const delayed = liveReadMocks().map((mock) =>
      mock.request.query === LIST_SHOW_AND_SELL_FINALIZATIONS ? { ...mock, delay: 800 } : mock,
    );
    renderReport(delayed);

    await screen.findByTestId('sales-table');
    await userEvent.setup().click(screen.getByRole('combobox', { name: 'Which report to show' }));

    expect(await screen.findByTestId('report-finalizations-loading')).toHaveTextContent('Loading version history…');
    expect(screen.queryByTestId('report-finalizations-incomplete')).toBeNull();
  }, 60000);

  it('asks the version history again when it came back short', async () => {
    // The screen's own retry re-walks the report reads; this list is a separate read, and
    // a reader told a version is missing needs the way to ask for it again.
    const older = { __typename: 'ShowAndSellFinalizationSummary', finalizationId: 'FINAL#1', versionNumber: 1, status: 'APPROVED', approvedAt: '2026-03-08T15:00:00Z', previousFinalizationId: null };
    const newer = { __typename: 'ShowAndSellFinalizationSummary', finalizationId: 'FINAL#2', versionNumber: 2, status: 'APPROVED', approvedAt: '2026-03-09T15:00:00Z', previousFinalizationId: 'FINAL#1' };
    const base = liveReadMocks().filter((mock) => (mock as { request: { query: unknown } }).request.query !== LIST_SHOW_AND_SELL_FINALIZATIONS);
    renderReport([
      ...base,
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 50 } }, connection('showAndSellFinalizations', [older], 'final-2')),
      {
        request: { query: LIST_SHOW_AND_SELL_FINALIZATIONS, variables: { showAndSellId: EVENT_ID, page: { limit: 50, cursor: 'final-2' } } },
        error: new Error('The version history dropped mid-list.'),
      },
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 50, cursor: 'final-2' } }, connection('showAndSellFinalizations', [newer])),
      // The retry asks for both halves, so both need an answer waiting.
      read(LIST_SHOW_AND_SELL_FINALIZATIONS, { showAndSellId: EVENT_ID, page: { limit: 50 } }, connection('showAndSellFinalizations', [older], 'final-2')),
    ]);

    await screen.findByTestId('sales-table');
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'Which report to show' }));
    expect(await screen.findByTestId('report-finalizations-incomplete')).toHaveTextContent('More versions could not be loaded');

    await user.click(screen.getByTestId('report-finalizations-retry'));

    expect(await screen.findByText('Version 2 — APPROVED, approved 2026-03-09T15:00:00Z')).toBeInTheDocument();
    expect(screen.queryByTestId('report-finalizations-incomplete')).toBeNull();
  }, 60000);

  it('refuses a version that no longer answers, instead of printing the collections alone', async () => {
    const mocks = [...liveReadMocks(), ...historicalReadMocks()].map((mock) =>
      mock.request.query === GET_SHOW_AND_SELL_FINALIZATION
        ? read(GET_SHOW_AND_SELL_FINALIZATION, { showAndSellId: EVENT_ID, finalizationId: 'FINAL#1' }, { showAndSellFinalization: null })
        : mock,
    );
    renderReport(mocks);

    await screen.findByTestId('sales-table');
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'Which report to show' }));
    await user.click(await screen.findByText('Version 1 — APPROVED, approved 2026-03-08T15:00:00Z'));

    // The four collections exist without the version record, and a report of them
    // without it would name a version that says nothing about them.
    const waiting = await screen.findByTestId('report-waiting');
    await waitFor(() => expect(within(waiting).getByText(/FINAL#1 does not exist on this event/)).toBeInTheDocument());
    expect(screen.getByTestId('report-csv')).toBeDisabled();
  }, 60000);

  it('says so when the event read itself refuses, rather than reporting an empty event', async () => {
    renderReport([
      read(GET_UNIT_CAMPAIGN, { unitCampaignId: CAMPAIGN_ID }, { unitCampaign: campaignFixture({ unitCampaignId: CAMPAIGN_ID, unitId: UNIT_ID }) }),
      { request: { query: GET_SHOW_AND_SELL, variables: { showAndSellId: EVENT_ID } }, error: new Error('Access denied') },
    ]);

    expect(await screen.findByText(/This event is not readable/)).toBeInTheDocument();
    expect(screen.queryByTestId('sales-table')).toBeNull();
  }, 60000);

  it('reports no rounding cents when the preview answers without any', async () => {
    const mocks = liveReadMocks().map((mock) =>
      mock.request.query === GET_SHOW_AND_SELL_FINALIZATION_PREVIEW
        ? read(GET_SHOW_AND_SELL_FINALIZATION_PREVIEW, { showAndSellId: EVENT_ID }, { showAndSellFinalizationPreview: null })
        : mock,
    );
    renderReport(mocks);

    // The base shares still split the pool exactly, and the Kernel's contribution is
    // stated as nothing rather than left off the table.
    expect(await screen.findByTestId('shares-table')).toBeInTheDocument();
    expect(screen.getByTestId('shares-total-roundingCreditCents')).toHaveTextContent('$0.00');
  }, 60000);

  it('refuses an event that belongs to another campaign, and says which one holds it', async () => {
    renderReport(liveReadMocks({ ...eventRow, unitCampaignId: 'UNITCAMP-someone-else' }));

    expect(await screen.findByText(/is held by UNITCAMP-someone-else/)).toBeInTheDocument();
    expect(screen.queryByTestId('sales-table')).toBeNull();
  }, 60000);
});
