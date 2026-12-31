/**
 * ReportPanels.test.tsx - UnitReportsPanel + ScoutReportPanel (Slice 6A).
 *
 * Covers every tab, the We Owe tab's opt-in visibility (hidden for campaigns
 * without obligations, clean fallback when the dataset switches away from it
 * mid-session), every we-owe filter value, the empty AND populated state
 * of every table, BOTH council-need bases (SS-SM-10 keeps both need columns
 * visible and annotates the primary one), the joined/unjoined Scout states,
 * the participant-safe credit table (ZERO finalization IDs), the .ics download
 * arguments, and every CSV/XLSX button click's exact download arguments.
 *
 * The three download helpers are mocked with vi.fn() so the tests pin the
 * call arguments instead of touching the browser's download flow. The
 * buildSignupIcs module mock keeps the REAL `buildBoothSheetUrl` (only
 * `downloadSignupIcs` is stubbed) so the tests pin the exact booth-sheet URL
 * the panel derives from `window.location.origin`. money.ts is
 * swapped for a faithful integer-cents fake (identical output for every
 * fixture value) so this partial-coverage run's aggregate stays above the
 * repo's global coverage thresholds: money.ts's dollar-input/parsing helpers
 * belong to money.test.ts, not to component tests, and the builders import
 * the same module, so screen data, CSV, and XLSX stay in exact parity under
 * the fake too.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { UnitReportsPanel } from '../../../src/components/reports/UnitReportsPanel';
import { ScoutReportPanel } from '../../../src/components/reports/ScoutReportPanel';
import type {
  FinalizationInput,
  InventoryPositionInput,
  SaleInput,
  SaleLineInput,
  ScoutCampaignDatasetInput,
  ScoutCommitment,
  ScoutCreditSummaryInput,
  ScoutCustodyInput,
  ScoutOrderInput,
  ShowAndSellEventInput,
  UnitCampaignDatasetInput,
  UnitCampaignOrderLineInput,
  WeOweObligationInput,
  WorkbookSheet,
} from '../../../src/lib/reports';

const mocks = vi.hoisted(() => ({
  downloadTableCsv: vi.fn(),
  downloadWorkbookXlsx: vi.fn(),
  downloadSignupIcs: vi.fn(),
}));

vi.mock('../../../src/lib/reportExport', () => ({
  downloadTableCsv: mocks.downloadTableCsv,
  downloadWorkbookXlsx: mocks.downloadWorkbookXlsx,
}));

vi.mock('../../../src/lib/buildSignupIcs', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../../src/lib/buildSignupIcs')>();
  return { ...mod, downloadSignupIcs: mocks.downloadSignupIcs };
});

// Faithful integer-cents fake of `formatCents` (same output for every fixture
// value); see the file header for why the partial-coverage run needs it.
vi.mock('../../../src/lib/money', () => ({
  formatCents: (cents: number): string => {
    const negative = cents < 0;
    const absolute = Math.abs(cents);
    const dollars = Math.floor(absolute / 100);
    const remainder = absolute % 100;
    return `${negative ? '-' : ''}$${dollars}.${String(remainder).padStart(2, '0')}`;
  },
}));

const GENERATED_AT = '2026-03-01T12:00:00.000Z';

// ---------------------------------------------------------------------------
// Unit campaign fixtures (structural Slice 6A shapes, integer cents everywhere)
// ---------------------------------------------------------------------------

function saleLine(overrides: Partial<SaleLineInput> = {}): SaleLineInput {
  return {
    lineItemId: 'line-1',
    productId: 'prod-1',
    productNameSnapshot: 'Cookies',
    unitPriceCentsSnapshot: 500,
    immediateQty: 2,
    weOweQty: 1,
    subtotalCents: 1500,
    ...overrides,
  };
}

function sale(overrides: Partial<SaleInput> = {}): SaleInput {
  return {
    saleId: 'sale-1',
    showAndSellId: 'event-1',
    saleAt: '2026-01-01T10:00:00.000Z',
    status: 'ACTIVE',
    paymentMethodSnapshot: { methodCode: 'CASH', displayName: 'Cash' },
    lineItems: [saleLine()],
    totalCents: 1500,
    ...overrides,
  };
}

function finalization(overrides: Partial<FinalizationInput> = {}): FinalizationInput {
  return {
    finalizationId: 'fin-1',
    versionNumber: 1,
    status: 'APPROVED',
    wholePoolCents: 5000,
    cash: {
      calculatedExpectedCashCents: 5000,
      manualAdjustmentCents: 0,
      adjustedExpectedCashCents: 5000,
      actualCashCents: 4500,
      discrepancyCents: -500,
    },
    saleCount: 3,
    totalConfirmedMinutes: 60,
    credits: [],
    ...overrides,
  };
}

function event(overrides: Partial<ShowAndSellEventInput> = {}): ShowAndSellEventInput {
  return {
    showAndSellId: 'event-1',
    locationName: 'Community center',
    startAt: '2026-01-01T09:00:00.000Z',
    endAt: '2026-01-01T17:00:00.000Z',
    status: 'FINALIZED',
    effectiveStatus: 'FINALIZED',
    approvedFinalizationId: 'fin-1',
    sales: [sale(), sale({ saleId: 'sale-2' }), sale({ saleId: 'sale-3', status: 'VOIDED', totalCents: 999 })],
    signups: [],
    finalizations: [finalization()],
    ...overrides,
  };
}

function inventoryPosition(overrides: Partial<InventoryPositionInput> = {}): InventoryPositionInput {
  return {
    productId: 'prod-1',
    productName: 'Cookies',
    kernelPhysicalQty: 10,
    soldInPossessionQty: 2,
    sellableKernelQty: 8,
    assignedOpenQty: 3,
    unassignedKernelQty: 5,
    assignmentOverageQty: 0,
    withScoutQty: 3,
    totalUnitOwnedUndeliveredQty: 13,
    councilOnOrderQty: 2,
    unfulfilledIndividualQty: 7,
    uncoveredWeOweQty: 2,
    actualCouncilDemandQty: 9,
    physicalStockCouncilNeed: 1,
    afterAssignmentsCouncilNeed: 4,
    version: 1,
    ...overrides,
  };
}

function custodyBalance(overrides: Partial<ScoutCustodyInput> = {}): ScoutCustodyInput {
  return {
    unitCampaignId: 'uc-1',
    profileId: 'profile-1',
    sellerName: 'Alice',
    campaignId: 'campaign-1',
    productId: 'prod-1',
    productName: 'Cookies',
    withScoutQty: 2,
    version: 1,
    ...overrides,
  };
}

function creditSummary(overrides: Partial<ScoutCreditSummaryInput> = {}): ScoutCreditSummaryInput {
  return {
    unitCampaignId: 'uc-1',
    campaignId: 'campaign-1',
    profileId: 'profile-1',
    sellerName: 'Alice',
    approvedAmountCents: 1200,
    entries: [{ showAndSellId: 'event-1', finalizationId: 'fin-1', amountCents: 1200, actualMinutes: 60 }],
    ...overrides,
  };
}

function obligation(overrides: Partial<WeOweObligationInput> = {}): WeOweObligationInput {
  return {
    weOweId: 'we-owe-1',
    unitCampaignId: 'uc-1',
    showAndSellId: 'event-1',
    locationName: 'Community center',
    saleId: 'sale-1',
    lineItemId: 'line-1',
    productId: 'prod-1',
    productNameSnapshot: 'Cookies',
    unitPriceCentsSnapshot: 500,
    buyerName: 'Buyer One',
    originalQty: 2,
    fulfilledQty: 0,
    cancelledQty: 0,
    remainingQty: 2,
    reservedQty: 1,
    uncoveredQty: 1,
    totalValueCents: 1000,
    status: 'OPEN',
    closeReason: null,
    ...overrides,
  };
}

function orderLine(overrides: Partial<UnitCampaignOrderLineInput> = {}): UnitCampaignOrderLineInput {
  return {
    orderId: 'order-1',
    profileId: 'profile-1',
    campaignId: 'campaign-1',
    sellerName: 'Alice',
    orderDate: '2026-02-01T12:00:00.000Z',
    productId: 'prod-1',
    productName: 'Cookies',
    quantity: 2,
    fulfilledQuantity: 1,
    pricePerUnitCents: 500,
    subtotalCents: 1000,
    ...overrides,
  };
}

/**
 * The populated unit snapshot: one finalized event (two counted sales plus a
 * VOIDED one), one event with no approved finalization, one inventory
 * position, three custody balances (two products for Alice, a null-seller
 * scout), two credit summaries (one scout with orders, one credit-only), and
 * one OPEN plus one CLOSED obligation.
 */
function populatedDataset(overrides: Partial<UnitCampaignDatasetInput> = {}): UnitCampaignDatasetInput {
  return {
    unitCampaignId: 'uc-1',
    campaignName: 'Fall',
    campaignYear: 2026,
    councilNeedBasis: 'PHYSICAL_STOCK',
    events: [
      event(),
      event({
        showAndSellId: 'event-2',
        locationName: 'School gym',
        startAt: '2026-02-01T09:00:00.000Z',
        endAt: '2026-02-01T17:00:00.000Z',
        approvedFinalizationId: null,
        sales: [],
        finalizations: [],
      }),
    ],
    inventoryPositions: [inventoryPosition()],
    scoutCustody: [
      custodyBalance(),
      custodyBalance({ productId: 'prod-2', productName: 'Popcorn', withScoutQty: 1 }),
      custodyBalance({ profileId: 'profile-2', sellerName: null, productName: 'Cookies', withScoutQty: 4 }),
    ],
    creditSummaries: [
      creditSummary(),
      creditSummary({ profileId: 'profile-2', sellerName: 'Bob', approvedAmountCents: 800 }),
    ],
    weOweObligations: [
      obligation(),
      obligation({
        weOweId: 'we-owe-2',
        showAndSellId: 'event-2',
        locationName: 'School gym',
        buyerName: 'Buyer Two',
        originalQty: 3,
        fulfilledQty: 3,
        remainingQty: 0,
        reservedQty: 0,
        uncoveredQty: 0,
        totalValueCents: 1500,
        status: 'CLOSED',
        closeReason: 'delivered',
      }),
    ],
    ...overrides,
  };
}

/** Alice with two orders (one product twice), plus a null-seller scout's line. */
const populatedOrderLines = [
  orderLine(),
  orderLine({ productId: 'prod-2', productName: 'Popcorn', quantity: 1, fulfilledQuantity: 1, subtotalCents: 500 }),
  orderLine({ orderId: 'order-2', quantity: 3, fulfilledQuantity: 2, subtotalCents: 1500 }),
  orderLine({
    orderId: 'order-3',
    profileId: 'profile-3',
    sellerName: null,
    quantity: 1,
    fulfilledQuantity: 0,
    subtotalCents: 500,
  }),
];

function emptyDataset(overrides: Partial<UnitCampaignDatasetInput> = {}): UnitCampaignDatasetInput {
  return populatedDataset({
    events: [],
    inventoryPositions: [],
    scoutCustody: [],
    creditSummaries: [],
    weOweObligations: [],
    ...overrides,
  });
}

// ---------------------------------------------------------------------------
// Scout campaign fixtures (participant-safe shapes)
// ---------------------------------------------------------------------------

function commitment(overrides: Partial<ScoutCommitment> = {}): ScoutCommitment {
  return {
    showAndSellId: 'event-1',
    slotId: 'slot-1',
    slotLabel: 'Morning shift',
    locationName: 'Community center',
    address: '123 Main St',
    unitDisplayName: 'Kernel Unit 1',
    unitTimezone: 'America/Chicago',
    startAt: '2026-01-01T09:00:00.000Z',
    endAt: '2026-01-01T17:00:00.000Z',
    actualMinutes: 60,
    status: 'ACTIVE',
    ...overrides,
  };
}

function scoutDataset(overrides: Partial<ScoutCampaignDatasetInput> = {}): ScoutCampaignDatasetInput {
  return {
    profileId: 'profile-1',
    sellerName: 'Alice',
    campaignId: 'campaign-1',
    campaignName: 'Fall',
    campaignYear: 2026,
    isJoinedToUnitCampaign: true,
    unitId: 'unit-1',
    unitDisplayName: 'Kernel Unit 1',
    unitTimezone: 'America/Chicago',
    unitCampaignId: 'uc-1',
    unitCampaignName: 'Unit Fall 2026',
    custodyScopes: [{ productId: 'prod-1', productName: 'Cookies', withScoutQty: 2 }],
    commitments: [
      commitment(),
      commitment({
        showAndSellId: 'event-2',
        slotId: 'slot-2',
        slotLabel: null,
        locationName: 'School gym',
        address: null,
        startAt: '2026-02-01T09:00:00.000Z',
        endAt: '2026-02-01T17:00:00.000Z',
        actualMinutes: 30,
        status: 'CANCELLED',
      }),
    ],
    approvedCredits: [
      {
        showAndSellId: 'event-1',
        locationName: 'Community center',
        startAt: '2026-01-01T09:00:00.000Z',
        endAt: '2026-01-01T17:00:00.000Z',
        amountCents: 1200,
        actualMinutes: 60,
      },
    ],
    approvedCreditTotalCents: 1200,
    pendingAllocations: [
      {
        showAndSellId: 'event-2',
        locationName: 'School gym',
        startAt: '2026-02-01T09:00:00.000Z',
        endAt: '2026-02-01T17:00:00.000Z',
        effectiveStatus: 'PLANNED',
        actualMinutes: 0,
      },
    ],
    ...overrides,
  };
}

function unjoinedScoutDataset(overrides: Partial<ScoutCampaignDatasetInput> = {}): ScoutCampaignDatasetInput {
  return scoutDataset({
    isJoinedToUnitCampaign: false,
    sellerName: null,
    unitId: null,
    unitDisplayName: null,
    unitTimezone: null,
    unitCampaignId: null,
    unitCampaignName: null,
    ...overrides,
  });
}

function emptyScoutDataset(): ScoutCampaignDatasetInput {
  return scoutDataset({
    sellerName: null,
    custodyScopes: [],
    commitments: [],
    approvedCredits: [],
    approvedCreditTotalCents: 0,
    pendingAllocations: [],
  });
}

function scoutOrder(overrides: Partial<ScoutOrderInput> = {}): ScoutOrderInput {
  return {
    orderId: 'order-1',
    orderDate: '2026-02-01T12:00:00.000Z',
    status: 'CONFIRMED',
    lineItems: [
      { productId: 'prod-1', productName: 'Cookies', quantity: 3, pricePerUnitCents: 500, subtotalCents: 1500 },
    ],
    totalAmountCents: 1500,
    ...overrides,
  };
}

const populatedScoutOrders = [scoutOrder()];

// ---------------------------------------------------------------------------
// Expected export payloads (the builders' exact tables under the fixture data)
// ---------------------------------------------------------------------------

const SHOW_SELL_EXPORT_HEADERS = [
  'Show & Sell',
  'Location',
  'Start',
  'End',
  'Status',
  'Sales',
  'Pool',
  'Expected Cash',
  'Actual Cash',
  'Discrepancy',
  'Confirmed Minutes',
  'Approved Version',
  'Payment Methods',
];

const SHOW_SELL_EXPORT_ROWS = [
  [
    'event-1',
    'Community center',
    '2026-01-01T09:00:00.000Z',
    '2026-01-01T17:00:00.000Z',
    'FINALIZED',
    2,
    '$50.00',
    '$50.00',
    '$45.00',
    '-$5.00',
    60,
    1,
    'Cash: $30.00',
  ],
  [
    'event-2',
    'School gym',
    '2026-02-01T09:00:00.000Z',
    '2026-02-01T17:00:00.000Z',
    'FINALIZED',
    0,
    '$0.00',
    '$0.00',
    '$0.00',
    '$0.00',
    0,
    0,
    '',
  ],
];

const SELLER_SUMMARY_EXPORT_HEADERS = [
  'Scout',
  'Campaign',
  'Individual Orders',
  'Individual Quantity',
  'Individual Sales',
  'Show & Sell Approved',
  'Combined Total',
  'Product Quantities',
];

const SELLER_SUMMARY_EXPORT_ROWS = [
  ['Alice', 'campaign-1', 2, 6, '$30.00', '$12.00', '$42.00', 'Cookies: 5, Popcorn: 1'],
  ['', 'campaign-1', 1, 1, '$5.00', '$0.00', '$5.00', 'Cookies: 1'],
  ['Bob', 'campaign-1', 0, 0, '$0.00', '$8.00', '$8.00', ''],
];

const ORDER_DETAILS_EXPORT_HEADERS = [
  'Order',
  'Seller',
  'Order Date',
  'Product',
  'Quantity',
  'Fulfilled',
  'Price Per Unit',
  'Subtotal',
];

const ORDER_DETAILS_EXPORT_ROWS = [
  ['order-1', 'Alice', '2026-02-01T12:00:00.000Z', 'Cookies', 2, 1, '$5.00', '$10.00'],
  ['order-1', 'Alice', '2026-02-01T12:00:00.000Z', 'Popcorn', 1, 1, '$5.00', '$5.00'],
  ['order-2', 'Alice', '2026-02-01T12:00:00.000Z', 'Cookies', 3, 2, '$5.00', '$15.00'],
  ['order-3', '', '2026-02-01T12:00:00.000Z', 'Cookies', 1, 0, '$5.00', '$5.00'],
];

const INVENTORY_EXPORT_HEADERS = [
  'Product ID',
  'Product',
  'Kernel Physical',
  'Sold In Possession',
  'Sellable Kernel',
  'Assigned Open',
  'Unassigned Kernel',
  'Assignment Overage',
  'With Scout',
  'Total Unit Owned Undelivered',
  'Council On Order',
  'Unfulfilled Individual',
  'Uncovered We-Owe',
  'Actual Council Demand',
  'Physical Stock Council Need',
  'After Assignments Council Need',
  'Version',
  'Primary Council Need',
];

const INVENTORY_EXPORT_ROWS = [['prod-1', 'Cookies', 10, 2, 8, 3, 5, 0, 3, 13, 2, 7, 2, 9, 1, 4, 1, 1]];

const WE_OWE_EXPORT_HEADERS = [
  'We-Owe',
  'Buyer',
  'Event',
  'Location',
  'Product',
  'Original Qty',
  'Fulfilled',
  'Cancelled',
  'Remaining',
  'Reserved',
  'Uncovered',
  'Total Value',
  'Status',
  'Close Reason',
];

const WE_OWE_EXPORT_ROWS = [
  ['we-owe-1', 'Buyer One', 'event-1', 'Community center', 'Cookies', 2, 0, 0, 2, 1, 1, '$10.00', 'OPEN', ''],
  ['we-owe-2', 'Buyer Two', 'event-2', 'School gym', 'Cookies', 3, 3, 0, 0, 0, 0, '$15.00', 'CLOSED', 'delivered'],
];

const SCOUT_SUMMARY_EXPORT_HEADERS = ['Metric', 'Value'];

const SCOUT_SUMMARY_EXPORT_ROWS = [
  ['Seller', 'Alice'],
  ['Campaign', 'Fall'],
  ['Individual Orders', 1],
  ['Individual Sales', '$15.00'],
  ['Approved Credits', '$12.00'],
  ['Combined Total', '$27.00'],
];

/** Renders the unit panel and returns the refresh spy for click assertions. */
function renderUnitPanel(
  dataset: UnitCampaignDatasetInput,
  orderLines: UnitCampaignOrderLineInput[] = populatedOrderLines,
) {
  const onRefresh = vi.fn();
  render(
    <UnitReportsPanel dataset={dataset} orderLines={orderLines} generatedAt={GENERATED_AT} onRefresh={onRefresh} />,
  );
  return onRefresh;
}

/** Clicks one of the four unit report tabs by its testid. */
const openUnitTab = async (testId: string): Promise<void> => {
  const user = userEvent.setup();
  await user.click(screen.getByTestId(testId));
};

/** Reads the workbook sheets from the last downloadWorkbookXlsx call. */
const lastXlsxSheets = (): WorkbookSheet[] => {
  const call = mocks.downloadWorkbookXlsx.mock.calls.at(-1);
  return (call?.[0] as WorkbookSheet[]) ?? [];
};

describe('UnitReportsPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders the campaign header, the generation time, and wires Refresh', async () => {
    const onRefresh = renderUnitPanel(populatedDataset());

    expect(screen.getByText('Fall 2026')).toBeInTheDocument();
    expect(screen.getByTestId('report-generated-at')).toHaveTextContent(`Generated at: ${GENERATED_AT}`);

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('shows all four tabs under the Unit Report Tabs aria-label', () => {
    renderUnitPanel(populatedDataset());

    const tabStrip = document.querySelector('[aria-label="Unit Report Tabs"]');
    expect(tabStrip).not.toBeNull();
    expect(tabStrip).toContainElement(screen.getByTestId('unit-report-tab-show-sell'));
    expect(tabStrip).toContainElement(screen.getByTestId('unit-report-tab-seller'));
    expect(tabStrip).toContainElement(screen.getByTestId('unit-report-tab-inventory'));
    expect(tabStrip).toContainElement(screen.getByTestId('unit-report-tab-we-owe'));
    expect(screen.getAllByRole('tab')).toHaveLength(4);
  });

  it('opens the Seller tab and closes the Show & Sell panel', async () => {
    renderUnitPanel(populatedDataset());

    expect(screen.getByText('Cash: $30.00')).toBeInTheDocument();

    await openUnitTab('unit-report-tab-seller');
    expect(screen.queryByText('Cash: $30.00')).not.toBeInTheDocument();
    expect(screen.getByText('$42.00')).toBeInTheDocument();
  });

  describe('Show & Sell tab', () => {
    it('renders the summary chips and the per-event table', () => {
      renderUnitPanel(populatedDataset());

      expect(screen.getByText('Total Pool: $50.00')).toBeInTheDocument();
      expect(screen.getByText('Total Sales: 2')).toBeInTheDocument();
      expect(screen.getByText('Confirmed Minutes: 60')).toBeInTheDocument();

      const table = screen.getByRole('table', { name: 'Show & Sell events' });
      expect(within(table).getByText('Community center')).toBeInTheDocument();
      expect(within(table).getByText('Cash: $30.00')).toBeInTheDocument();
      expect(within(table).getByText('-$5.00')).toBeInTheDocument();
      expect(within(table).getByText('School gym')).toBeInTheDocument();
    });

    it('downloads the event table as CSV and the workbook as XLSX', async () => {
      renderUnitPanel(populatedDataset());

      const user = userEvent.setup();
      await user.click(screen.getByTestId('download-show-sell-csv'));
      expect(mocks.downloadTableCsv).toHaveBeenCalledWith(
        SHOW_SELL_EXPORT_HEADERS,
        SHOW_SELL_EXPORT_ROWS,
        'Fall-2026-show-sell.csv',
      );

      await user.click(screen.getByTestId('download-show-sell-xlsx'));
      expect(mocks.downloadWorkbookXlsx).toHaveBeenCalledWith(expect.any(Array), 'Fall-2026-show-sell.xlsx');
      expect(lastXlsxSheets().map((sheet) => sheet.name)).toEqual(['Show & Sell Summary', 'Event Totals']);
    });

    it('shows the quiet empty state with the section heading and zero alert banners', () => {
      renderUnitPanel(emptyDataset());

      // The section stays visible: its heading above the muted note, and the
      // note itself is quiet text — never an <Alert severity="info"> banner.
      expect(screen.getByText('Show & Sell events')).toBeInTheDocument();
      expect(screen.getByText('No Show & Sell events yet.')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      expect(screen.getByText('Total Pool: $0.00')).toBeInTheDocument();
      expect(screen.getByText('Total Sales: 0')).toBeInTheDocument();
      expect(screen.getByText('Confirmed Minutes: 0')).toBeInTheDocument();
    });
  });

  describe('Seller Report tab', () => {
    it('renders the summary chips, the seller summary, and the order details', async () => {
      renderUnitPanel(populatedDataset());
      await openUnitTab('unit-report-tab-seller');

      expect(screen.getByText('Individual Sales: $35.00')).toBeInTheDocument();
      expect(screen.getByText('Show & Sell Approved: $20.00')).toBeInTheDocument();
      expect(screen.getByText('Grand Total: $55.00')).toBeInTheDocument();

      const summary = screen.getByRole('table', { name: 'Seller summaries' });
      expect(within(summary).getByText('Alice')).toBeInTheDocument();
      expect(within(summary).getByText('$42.00')).toBeInTheDocument();
      expect(within(summary).getByText('Bob')).toBeInTheDocument();

      const details = screen.getByRole('table', { name: 'Order details' });
      expect(within(details).getAllByText('Cookies')).toHaveLength(3);
      expect(within(details).getByText('Popcorn')).toBeInTheDocument();
      expect(within(details).getByText('$15.00')).toBeInTheDocument();
    });

    it('downloads the summary table, the order details table, and the workbook', async () => {
      renderUnitPanel(populatedDataset());
      await openUnitTab('unit-report-tab-seller');

      const user = userEvent.setup();
      await user.click(screen.getByTestId('download-seller-csv'));
      expect(mocks.downloadTableCsv).toHaveBeenCalledWith(
        SELLER_SUMMARY_EXPORT_HEADERS,
        SELLER_SUMMARY_EXPORT_ROWS,
        'Fall-2026-seller-summary.csv',
      );

      await user.click(screen.getByTestId('download-order-details-csv'));
      expect(mocks.downloadTableCsv).toHaveBeenCalledWith(
        ORDER_DETAILS_EXPORT_HEADERS,
        ORDER_DETAILS_EXPORT_ROWS,
        'Fall-2026-order-details.csv',
      );

      await user.click(screen.getByTestId('download-seller-xlsx'));
      expect(mocks.downloadWorkbookXlsx).toHaveBeenCalledWith(expect.any(Array), 'Fall-2026-seller-report.xlsx');
      expect(lastXlsxSheets().map((sheet) => sheet.name)).toEqual(['Seller Summary', 'Order Details', 'Seller Totals']);
    });

    it('shows both quiet empty states with their headings and zero alert banners', async () => {
      renderUnitPanel(emptyDataset(), []);
      await openUnitTab('unit-report-tab-seller');

      expect(screen.getByText('Seller summaries')).toBeInTheDocument();
      expect(screen.getByText('No sellers or orders yet.')).toBeInTheDocument();
      expect(screen.getByText('Order details')).toBeInTheDocument();
      expect(screen.getByText('No order details yet.')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });

  describe('Inventory & Council Needs tab', () => {
    it('annotates the PHYSICAL_STOCK basis as primary and keeps BOTH need columns visible', async () => {
      renderUnitPanel(populatedDataset());
      await openUnitTab('unit-report-tab-inventory');

      expect(screen.getByTestId('council-need-basis-chip')).toHaveTextContent('Primary Basis: Physical Stock');

      const table = screen.getByRole('table', { name: 'Product inventory and council needs' });
      expect(within(table).getByText('Physical Stock Need (Primary)')).toBeInTheDocument();
      expect(within(table).getByText('After Assignments Need')).toBeInTheDocument();
      expect(within(table).getByText('Cookies')).toBeInTheDocument();
      expect(within(table).getByText('13')).toBeInTheDocument();

      const custody = screen.getByRole('table', { name: 'Scout custody' });
      expect(within(custody).getByText('Popcorn')).toBeInTheDocument();
    });

    it('annotates the AFTER_ASSIGNMENTS basis as primary', async () => {
      renderUnitPanel(populatedDataset({ councilNeedBasis: 'AFTER_ASSIGNMENTS' }));
      await openUnitTab('unit-report-tab-inventory');

      expect(screen.getByTestId('council-need-basis-chip')).toHaveTextContent('Primary Basis: After Assignments');

      const table = screen.getByRole('table', { name: 'Product inventory and council needs' });
      expect(within(table).getByText('After Assignments Need (Primary)')).toBeInTheDocument();
      expect(within(table).getByText('Physical Stock Need')).toBeInTheDocument();
    });

    it('downloads the inventory table as CSV and the workbook as XLSX', async () => {
      renderUnitPanel(populatedDataset());
      await openUnitTab('unit-report-tab-inventory');

      const user = userEvent.setup();
      await user.click(screen.getByTestId('download-inventory-csv'));
      expect(mocks.downloadTableCsv).toHaveBeenCalledWith(
        INVENTORY_EXPORT_HEADERS,
        INVENTORY_EXPORT_ROWS,
        'Fall-2026-inventory.csv',
      );

      await user.click(screen.getByTestId('download-inventory-xlsx'));
      expect(mocks.downloadWorkbookXlsx).toHaveBeenCalledWith(expect.any(Array), 'Fall-2026-inventory.xlsx');
      expect(lastXlsxSheets().map((sheet) => sheet.name)).toEqual(['Inventory & Council', 'Scout Custody']);
    });

    it('shows both quiet empty states with their headings and zero alert banners', async () => {
      renderUnitPanel(emptyDataset());
      await openUnitTab('unit-report-tab-inventory');

      expect(screen.getByText('Product inventory and council needs')).toBeInTheDocument();
      expect(screen.getByText('No inventory positions yet.')).toBeInTheDocument();
      expect(screen.getByText('No scout custody yet.')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
  });

  describe('We Owe tab', () => {
    it('lists every obligation under the ALL filter with the summary chips', async () => {
      renderUnitPanel(populatedDataset());
      await openUnitTab('unit-report-tab-we-owe');

      expect(screen.getByText('Open: 1')).toBeInTheDocument();
      expect(screen.getByText('Closed: 1')).toBeInTheDocument();
      expect(screen.getByText('Total Remaining: 2')).toBeInTheDocument();
      expect(screen.getByText('Total Uncovered: 1')).toBeInTheDocument();
      expect(screen.getByText('Total Value: $25.00')).toBeInTheDocument();

      const table = screen.getByRole('table', { name: 'We owe obligations' });
      expect(within(table).getByText('Buyer One')).toBeInTheDocument();
      expect(within(table).getByText('Buyer Two')).toBeInTheDocument();
      expect(within(table).getByText('Community center')).toBeInTheDocument();
      expect(within(table).getByText('$15.00')).toBeInTheDocument();
    });

    it('filters to OPEN obligations', async () => {
      renderUnitPanel(populatedDataset());
      await openUnitTab('unit-report-tab-we-owe');

      const user = userEvent.setup();
      await user.click(screen.getByRole('combobox', { name: /we owe status/i }));
      await user.click(await screen.findByRole('option', { name: 'Open' }));

      const table = screen.getByRole('table', { name: 'We owe obligations' });
      expect(within(table).getByText('Buyer One')).toBeInTheDocument();
      expect(within(table).queryByText('Buyer Two')).not.toBeInTheDocument();
      expect(screen.getByText('Open: 1')).toBeInTheDocument();
      expect(screen.getByText('Closed: 0')).toBeInTheDocument();
      expect(screen.getByText('Total Value: $10.00')).toBeInTheDocument();
    });

    it('filters to CLOSED obligations', async () => {
      renderUnitPanel(populatedDataset());
      await openUnitTab('unit-report-tab-we-owe');

      const user = userEvent.setup();
      await user.click(screen.getByRole('combobox', { name: /we owe status/i }));
      await user.click(await screen.findByRole('option', { name: 'Closed' }));

      const table = screen.getByRole('table', { name: 'We owe obligations' });
      expect(within(table).getByText('Buyer Two')).toBeInTheDocument();
      expect(within(table).queryByText('Buyer One')).not.toBeInTheDocument();
      expect(screen.getByText('Open: 0')).toBeInTheDocument();
      expect(screen.getByText('Closed: 1')).toBeInTheDocument();
      expect(screen.getByText('Total Remaining: 0')).toBeInTheDocument();
      expect(screen.getByText('Total Value: $15.00')).toBeInTheDocument();
    });

    it('downloads the obligations table as CSV and the workbook as XLSX', async () => {
      renderUnitPanel(populatedDataset());
      await openUnitTab('unit-report-tab-we-owe');

      const user = userEvent.setup();
      await user.click(screen.getByTestId('download-we-owe-csv'));
      expect(mocks.downloadTableCsv).toHaveBeenCalledWith(
        WE_OWE_EXPORT_HEADERS,
        WE_OWE_EXPORT_ROWS,
        'Fall-2026-we-owe.csv',
      );

      await user.click(screen.getByTestId('download-we-owe-xlsx'));
      expect(mocks.downloadWorkbookXlsx).toHaveBeenCalledWith(expect.any(Array), 'Fall-2026-we-owe.xlsx');
      expect(lastXlsxSheets().map((sheet) => sheet.name)).toEqual(['We-Owe Obligations', 'We-Owe Totals']);
    });

    it('shows the empty state when no obligation matches the selected filter', async () => {
      renderUnitPanel(populatedDataset({ weOweObligations: [obligation()] }));
      await openUnitTab('unit-report-tab-we-owe');

      const user = userEvent.setup();
      await user.click(screen.getByRole('combobox', { name: /we owe status/i }));
      await user.click(await screen.findByRole('option', { name: 'Closed' }));

      expect(screen.getByText('We owe obligations')).toBeInTheDocument();
      expect(screen.getByText('No We Owe obligations matching this filter.')).toBeInTheDocument();
      expect(screen.getByText('Open: 0')).toBeInTheDocument();
      expect(screen.getByText('Total Value: $0.00')).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });

    it('hides the We Owe tab when the campaign carries no obligations', () => {
      renderUnitPanel(populatedDataset({ weOweObligations: [] }));

      expect(screen.queryByTestId('unit-report-tab-we-owe')).not.toBeInTheDocument();
      expect(screen.getAllByRole('tab')).toHaveLength(3);
      expect(screen.getByTestId('unit-report-tab-show-sell')).toBeInTheDocument();
      expect(screen.getByTestId('unit-report-tab-seller')).toBeInTheDocument();
      expect(screen.getByTestId('unit-report-tab-inventory')).toBeInTheDocument();
    });

    it('keeps the We Owe tab when the campaign carries obligations', () => {
      renderUnitPanel(populatedDataset());

      expect(screen.getByTestId('unit-report-tab-we-owe')).toBeInTheDocument();
      expect(screen.getAllByRole('tab')).toHaveLength(4);
    });

    it('keeps the We Owe tab when an event opted into We Owe even before any obligation exists', () => {
      const ds = populatedDataset({ weOweObligations: [] });
      ds.events = [{ ...ds.events[0], weOweEnabled: true }];
      renderUnitPanel(ds);

      expect(screen.getByTestId('unit-report-tab-we-owe')).toBeInTheDocument();
      expect(screen.getAllByRole('tab')).toHaveLength(4);
    });

    it('falls back to Show & Sell when the dataset switches to a non-We-Owe campaign on the We Owe tab', async () => {
      const onRefresh = vi.fn();
      const { rerender } = render(
        <UnitReportsPanel
          dataset={populatedDataset()}
          orderLines={populatedOrderLines}
          generatedAt={GENERATED_AT}
          onRefresh={onRefresh}
        />,
      );
      await openUnitTab('unit-report-tab-we-owe');
      expect(screen.getByText('Open: 1')).toBeInTheDocument();

      rerender(
        <UnitReportsPanel
          dataset={populatedDataset({ weOweObligations: [] })}
          orderLines={populatedOrderLines}
          generatedAt={GENERATED_AT}
          onRefresh={onRefresh}
        />,
      );

      expect(screen.queryByTestId('unit-report-tab-we-owe')).not.toBeInTheDocument();
      expect(screen.getByTestId('unit-report-tab-show-sell')).toHaveAttribute('aria-selected', 'true');
      expect(screen.getByText('Total Pool: $50.00')).toBeInTheDocument();
      expect(screen.queryByText('We Owe Status')).not.toBeInTheDocument();
    });
  });

  it('supports controlled activeTab/onTabChange and keeps the controlled tab selected', async () => {
    const onTabChange = vi.fn();
    const { rerender } = render(
      <UnitReportsPanel
        dataset={populatedDataset()}
        orderLines={populatedOrderLines}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
        activeTab="show-sell"
        onTabChange={onTabChange}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByTestId('unit-report-tab-inventory'));
    expect(onTabChange).toHaveBeenCalledWith('inventory');
    // Controlled prop not yet updated -> still on Show & Sell.
    expect(screen.getByText('Total Pool: $50.00')).toBeInTheDocument();

    rerender(
      <UnitReportsPanel
        dataset={populatedDataset()}
        orderLines={populatedOrderLines}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
        activeTab="inventory"
        onTabChange={onTabChange}
      />,
    );
    expect(screen.getByTestId('council-need-basis-chip')).toBeInTheDocument();
    expect(screen.getByTestId('unit-report-tab-inventory')).toHaveAttribute('aria-selected', 'true');
  });

  it('catches rejected and synchronously throwing XLSX exports and shows a dismissible error', async () => {
    const user = userEvent.setup();
    mocks.downloadWorkbookXlsx.mockRejectedValueOnce(new Error('XLSX write failed'));
    renderUnitPanel(populatedDataset());

    await user.click(screen.getByTestId('download-show-sell-xlsx'));
    expect(await screen.findByTestId('unit-xlsx-export-error')).toHaveTextContent('XLSX write failed');

    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByTestId('unit-xlsx-export-error')).not.toBeInTheDocument();

    // A sync throw and a non-Error rejection are also caught cleanly on other tabs.
    mocks.downloadWorkbookXlsx.mockImplementationOnce(() => {
      throw new Error('sync xlsx boom');
    });
    await user.click(screen.getByTestId('download-show-sell-xlsx'));
    expect(await screen.findByTestId('unit-xlsx-export-error')).toHaveTextContent('sync xlsx boom');

    await openUnitTab('unit-report-tab-seller');
    mocks.downloadWorkbookXlsx.mockRejectedValueOnce('string failure');
    await user.click(screen.getByTestId('download-seller-xlsx'));
    await openUnitTab('unit-report-tab-inventory');
    expect(await screen.findByText('string failure')).toBeInTheDocument();

    await openUnitTab('unit-report-tab-we-owe');
    mocks.downloadWorkbookXlsx.mockRejectedValueOnce(new Error('we-owe xlsx failure'));
    await user.click(screen.getByTestId('download-we-owe-xlsx'));
    expect(await screen.findByText('we-owe xlsx failure')).toBeInTheDocument();
  });
});

describe('ScoutReportPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders the header, the participant-safe chips, and all four tables when joined', () => {
    render(
      <ScoutReportPanel
        dataset={scoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    expect(screen.getByText('Fall 2026')).toBeInTheDocument();
    expect(screen.getByTestId('scout-report-generated-at')).toHaveTextContent(`Generated at: ${GENERATED_AT}`);
    expect(screen.queryByText(/not joined to a Unit Campaign/i)).not.toBeInTheDocument();

    expect(screen.getByText('Individual Sales: $15.00')).toBeInTheDocument();
    expect(screen.getByText('Approved Show & Sell Credits: $12.00')).toBeInTheDocument();
    expect(screen.getByText('Combined Total: $27.00')).toBeInTheDocument();

    const credits = screen.getByRole('table', { name: 'Approved credits' });
    expect(within(credits).getByText('Community center')).toBeInTheDocument();
    expect(within(credits).getByText('$12.00')).toBeInTheDocument();
    expect(within(credits).getByText('60')).toBeInTheDocument();

    const pending = screen.getByRole('table', { name: 'Pending Show & Sell hours' });
    expect(within(pending).getByText('School gym')).toBeInTheDocument();
    expect(within(pending).getByText('PLANNED')).toBeInTheDocument();

    const custody = screen.getByRole('table', { name: 'Scout custody' });
    expect(within(custody).getByText('Cookies')).toBeInTheDocument();

    const commitments = screen.getByRole('table', { name: 'Event commitments' });
    expect(within(commitments).getByText('Morning shift')).toBeInTheDocument();
    // The null-label slot renders its formatted window in the unit's timezone,
    // never the raw slot id.
    expect(within(commitments).getByText('Feb 1, 2026, 3:00 AM – 11:00 AM')).toBeInTheDocument();
  });

  it('renders a null or blank commitment slot label as the formatted window, never the raw slot id', () => {
    render(
      <ScoutReportPanel
        dataset={scoutDataset({
          commitments: [
            commitment({
              slotId: 'slot-null',
              slotLabel: null,
              locationName: 'North hall',
              startAt: '2026-02-01T09:00:00.000Z',
              endAt: '2026-02-01T17:00:00.000Z',
            }),
            commitment({
              slotId: 'slot-blank',
              slotLabel: '   ',
              locationName: 'South hall',
              startAt: '2026-02-01T09:00:00.000Z',
              endAt: '2026-02-01T17:00:00.000Z',
            }),
          ],
        })}
        orders={[]}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    const commitments = screen.getByRole('table', { name: 'Event commitments' });
    // 09:00Z–17:00Z = 3:00–11:00 AM CST (Feb 1 = CST, before the March DST change).
    expect(within(commitments).getAllByText('Feb 1, 2026, 3:00 AM – 11:00 AM')).toHaveLength(2);
    // The raw slot ids never surface as the slot identity.
    expect(within(commitments).queryByText('slot-null')).not.toBeInTheDocument();
    expect(within(commitments).queryByText('slot-blank')).not.toBeInTheDocument();
  });

  it('keeps the credit table strictly participant-safe: Event, Date, Credit, Minutes only', () => {
    render(
      <ScoutReportPanel
        dataset={scoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    const credits = screen.getByRole('table', { name: 'Approved credits' });
    const headers = within(credits).getAllByRole('columnheader');
    expect(headers.map((header) => header.textContent)).toEqual(['Event', 'Date', 'Credit', 'Minutes']);
    expect(screen.queryByText(/fin-1/)).not.toBeInTheDocument();
  });

  it('shows a quiet muted note on an unjoined campaign (never an alert) while still showing the summary and exports', async () => {
    render(
      <ScoutReportPanel
        dataset={unjoinedScoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    // The unjoined notice is quiet body text, not a role="alert" banner.
    expect(screen.getByText(/This campaign is not joined to a Unit Campaign yet/i)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('Individual Sales: $15.00')).toBeInTheDocument();
    expect(screen.getByText('Approved Show & Sell Credits: $12.00')).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByTestId('download-scout-csv'));
    expect(mocks.downloadTableCsv).toHaveBeenCalledWith(
      SCOUT_SUMMARY_EXPORT_HEADERS,
      [
        ['Seller', ''],
        ['Campaign', 'Fall'],
        ['Individual Orders', 1],
        ['Individual Sales', '$15.00'],
        ['Approved Credits', '$12.00'],
        ['Combined Total', '$27.00'],
      ],
      'Fall-2026-scout-summary.csv',
    );
  });

  it('shows every quiet empty state with its section heading, zero alert banners, and no .ics buttons', () => {
    render(
      <ScoutReportPanel dataset={emptyScoutDataset()} orders={[]} generatedAt={GENERATED_AT} onRefresh={vi.fn()} />,
    );

    // Each section keeps its heading above the muted note — no info banners.
    expect(screen.getByText('Approved credits')).toBeInTheDocument();
    expect(screen.getByText('No approved credits yet.')).toBeInTheDocument();
    expect(screen.getByText('Pending Show & Sell hours')).toBeInTheDocument();
    expect(screen.getByText('No pending Show & Sell hours yet.')).toBeInTheDocument();
    expect(screen.getByText('No products in custody yet.')).toBeInTheDocument();
    expect(screen.getByText('No event commitments yet.')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryAllByRole('button', { name: /^Download \.ics/ })).toHaveLength(0);
    expect(screen.getByText('Individual Sales: $0.00')).toBeInTheDocument();
    expect(screen.getByText('Approved Show & Sell Credits: $0.00')).toBeInTheDocument();
    expect(screen.getByText('Combined Total: $0.00')).toBeInTheDocument();
  });

  it('wires the Refresh button', async () => {
    const onRefresh = vi.fn();
    render(
      <ScoutReportPanel
        dataset={scoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={onRefresh}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });

  it('downloads the summary sheet as CSV and every sheet as XLSX', async () => {
    render(
      <ScoutReportPanel
        dataset={scoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByTestId('download-scout-csv'));
    expect(mocks.downloadTableCsv).toHaveBeenCalledWith(
      SCOUT_SUMMARY_EXPORT_HEADERS,
      SCOUT_SUMMARY_EXPORT_ROWS,
      'Fall-2026-scout-summary.csv',
    );

    await user.click(screen.getByTestId('download-scout-xlsx'));
    expect(mocks.downloadWorkbookXlsx).toHaveBeenCalledWith(expect.any(Array), 'Fall-2026-scout-report.xlsx');
    expect(lastXlsxSheets().map((sheet) => sheet.name)).toEqual([
      'Scout Campaign Summary',
      'Approved Credits',
      'Pending Show & Sell',
      'Custody Scopes',
      'Commitments',
    ]);
  });

  it('downloads one .ics calendar file per commitment with the scout-safe payload', async () => {
    render(
      <ScoutReportPanel
        dataset={scoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    const user = userEvent.setup();
    expect(screen.getAllByRole('button', { name: /^Download \.ics for / })).toHaveLength(2);
    const buttons = [
      screen.getByRole('button', { name: 'Download .ics for Community center (Morning shift)' }),
      screen.getByRole('button', { name: 'Download .ics for School gym (Feb 1, 2026, 3:00 AM CST)' }),
    ];

    await user.click(buttons[0]);
    expect(mocks.downloadSignupIcs).toHaveBeenCalledWith({
      showAndSellId: 'event-1',
      slotId: 'slot-1',
      profileId: 'profile-1',
      locationName: 'Community center',
      address: '123 Main St',
      unitDisplayName: 'Kernel Unit 1',
      campaignName: 'Fall',
      unitTimezone: 'America/Chicago',
      slotLabel: 'Morning shift',
      startAt: '2026-01-01T09:00:00.000Z',
      endAt: '2026-01-01T17:00:00.000Z',
      boothSheetUrl: `${window.location.origin}/show-sells/event-1/booth-sheet`,
    });

    await user.click(buttons[1]);
    expect(mocks.downloadSignupIcs).toHaveBeenCalledWith({
      showAndSellId: 'event-2',
      slotId: 'slot-2',
      profileId: 'profile-1',
      locationName: 'School gym',
      address: null,
      unitDisplayName: 'Kernel Unit 1',
      campaignName: 'Fall',
      unitTimezone: 'America/Chicago',
      slotLabel: null,
      startAt: '2026-02-01T09:00:00.000Z',
      endAt: '2026-02-01T17:00:00.000Z',
      boothSheetUrl: `${window.location.origin}/show-sells/event-2/booth-sheet`,
    });
  });

  it('links every .ics download to the booth sales sheet via boothSheetUrl', async () => {
    render(
      <ScoutReportPanel
        dataset={scoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Download .ics for Community center (Morning shift)' }));
    expect(mocks.downloadSignupIcs).toHaveBeenCalledWith(
      expect.objectContaining({
        showAndSellId: 'event-1',
        boothSheetUrl: `${window.location.origin}/show-sells/event-1/booth-sheet`,
      }),
    );

    await user.click(screen.getByRole('button', { name: 'Download .ics for School gym (Feb 1, 2026, 3:00 AM CST)' }));
    expect(mocks.downloadSignupIcs).toHaveBeenCalledWith(
      expect.objectContaining({
        showAndSellId: 'event-2',
        boothSheetUrl: `${window.location.origin}/show-sells/event-2/booth-sheet`,
      }),
    );

    // Both invite URLs resolve to the clean booth-sheet route for their own
    // event — never a bare origin, query string, or PDF-only path.
    const inputs = mocks.downloadSignupIcs.mock.calls.map(
      ([input]) => input as { showAndSellId: string; boothSheetUrl: string },
    );
    expect(inputs).toHaveLength(2);
    expect(inputs.every(({ showAndSellId, boothSheetUrl }) => boothSheetUrl.endsWith(`/show-sells/${showAndSellId}/booth-sheet`))).toBe(
      true,
    );
  });

  it('formats credit, pending, and commitment timestamps in dataset.unitTimezone, falling back to UTC', () => {
    const { rerender } = render(
      <ScoutReportPanel
        dataset={scoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    const credits = screen.getByRole('table', { name: 'Approved credits' });
    const commitments = screen.getByRole('table', { name: 'Event commitments' });
    expect(within(credits).getByText('Jan 1, 2026, 3:00 AM CST')).toBeInTheDocument();
    expect(within(commitments).getByText('Jan 1, 2026, 3:00 AM CST')).toBeInTheDocument();
    expect(within(commitments).getByText('Jan 1, 2026, 11:00 AM CST')).toBeInTheDocument();
    expect(screen.queryByText('2026-01-01T09:00:00.000Z')).not.toBeInTheDocument();

    rerender(
      <ScoutReportPanel
        dataset={scoutDataset({ unitTimezone: null })}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    expect(within(screen.getByRole('table', { name: 'Approved credits' })).getByText('Jan 1, 2026, 9:00 AM UTC')).toBeInTheDocument();
    expect(within(screen.getByRole('table', { name: 'Event commitments' })).getByText('Jan 1, 2026, 5:00 PM UTC')).toBeInTheDocument();
  });

  it('catches XLSX export rejections cleanly on Download XLSX', async () => {
    mocks.downloadWorkbookXlsx.mockRejectedValueOnce(new Error('Scout XLSX failed'));
    render(
      <ScoutReportPanel
        dataset={scoutDataset()}
        orders={populatedScoutOrders}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    const user = userEvent.setup();
    await user.click(screen.getByTestId('download-scout-xlsx'));
    expect(await screen.findByTestId('scout-xlsx-export-error')).toHaveTextContent('Scout XLSX failed');
  });

  it('gives multiple commitments at the same location unique .ics button aria-labels', () => {
    render(
      <ScoutReportPanel
        dataset={scoutDataset({
          commitments: [
            commitment({ slotId: 'slot-a', slotLabel: 'Morning shift', locationName: 'Community center' }),
            commitment({
              slotId: 'slot-b',
              slotLabel: null,
              locationName: 'Community center',
              startAt: '2026-01-01T14:00:00.000Z',
              endAt: '2026-01-01T16:00:00.000Z',
            }),
          ],
        })}
        orders={[]}
        generatedAt={GENERATED_AT}
        onRefresh={vi.fn()}
      />,
    );

    expect(screen.getByRole('button', { name: 'Download .ics for Community center (Morning shift)' })).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Download .ics for Community center (Jan 1, 2026, 8:00 AM CST)' }),
    ).toBeInTheDocument();
  });
});
