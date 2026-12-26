/**
 * End-to-end behavior test for CampaignReportsPage XLSX sanitization and
 * reports page views.
 *
 * Verifies that user-controlled seller and customer names are neutralized
 * in the generated Seller Report and Order Details Excel workbooks before
 * XLSX.writeFile is called, preventing formula injection (#141), and that
 * the reports pages render money from the integer-cents money fields
 * (totalAmountCents / pricePerUnitCents / subtotalCents) via formatCents.
 *
 * The page selects campaigns from the caller's own profiles (listMyProfiles
 * + listCampaignsByProfile); getUnitReport still serves legacy dollar Float
 * totals until Slice 6 retires it. The ReportsPage suite here is its only
 * coverage, so it also pins the download buttons and the mobile collapse.
 */
import '@testing-library/jest-dom';
import { describe, test, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';

vi.mock('xlsx', async (importOriginal) => {
  const mod = await importOriginal<typeof import('xlsx')>();
  return {
    ...mod,
    writeFile: vi.fn(),
  };
});

import * as XLSX from 'xlsx';
import { CampaignReportsPage } from '../src/pages/CampaignReportsPage';
import { ReportsPage } from '../src/pages/ReportsPage';
import {
  GET_UNIT_REPORT,
  LIST_MY_PROFILES,
  LIST_CAMPAIGNS_BY_PROFILE,
  LIST_ORDERS_BY_CAMPAIGN,
} from '../src/lib/graphql';

// The xlsx mock above replaces writeFile; every export path ends here.
const writeFileMock = vi.mocked(XLSX.writeFile);

beforeEach(() => {
  writeFileMock.mockImplementation(() => undefined);
  writeFileMock.mockClear();
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const TEST_PROFILE = {
  __typename: 'SellerProfile' as const,
  profileId: 'profile-1',
  ownerAccountId: 'account-1',
  sellerName: 'Scout Alpha',
  createdAt: '2025-01-01T00:00:00Z',
  updatedAt: '2025-01-01T00:00:00Z',
  isOwner: true,
  permissions: ['READ', 'WRITE'] as const,
};

const OTHER_PROFILE = {
  __typename: 'SellerProfile' as const,
  profileId: 'profile-2',
  ownerAccountId: 'account-1',
  sellerName: 'Scout Beta',
  createdAt: '2025-01-01T00:00:00Z',
  updatedAt: '2025-01-01T00:00:00Z',
  isOwner: true,
  permissions: ['READ', 'WRITE'] as const,
};

// A campaign with a scout unit identity: getUnitReport can run for it.
const TEST_CAMPAIGN = {
  __typename: 'Campaign' as const,
  campaignId: 'campaign-1',
  profileId: 'profile-1',
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  catalogId: 'catalog-1',
  unitType: 'Troop',
  unitNumber: 101,
  city: 'Springfield',
  state: 'IL',
  isActive: true,
  createdAt: '2025-01-01T00:00:00Z',
  updatedAt: '2025-01-01T00:00:00Z',
  totalOrders: 3,
  totalRevenueCents: 14000,
};

// A campaign without a unit identity: cannot generate a unit report.
const CAMPAIGN_WITHOUT_UNIT = {
  __typename: 'Campaign' as const,
  campaignId: 'campaign-2',
  profileId: 'profile-1',
  campaignName: 'Spring Fundraiser',
  campaignYear: 2025,
  catalogId: 'catalog-2',
  city: 'Springfield',
  state: 'IL',
  isActive: true,
  createdAt: '2025-03-01T00:00:00Z',
  updatedAt: '2025-03-01T00:00:00Z',
};

const INACTIVE_CAMPAIGN = {
  __typename: 'Campaign' as const,
  campaignId: 'campaign-3',
  profileId: 'profile-1',
  campaignName: 'Winter Fundraiser',
  campaignYear: 2025,
  catalogId: 'catalog-3',
  unitType: 'Troop',
  unitNumber: 101,
  isActive: false,
  createdAt: '2025-01-01T00:00:00Z',
  updatedAt: '2025-01-01T00:00:00Z',
};

// Formula-triggering names simulate a malicious seller/customer trying to
// inject a spreadsheet formula.
const MALICIOUS_SELLER_NAME = '=HYPERLINK("http://evil.example","Scout Alpha")';
const MALICIOUS_CUSTOMER_NAME = '@SUM(A:A)';
const SAFE_SELLER_NAME = 'Scout Gamma';

// Line items are integer cents (pricePerUnitCents, subtotalCents); the
// report-level money fields are legacy dollar Floats from getUnitReport.
// Seller A holds two orders so Caramel Corn accumulates twice (both arms of
// the product-total guards); seller B holds no Butter Corn, so its per-
// seller Butter total is legitimately zero.
const UNIT_REPORT = {
  __typename: 'UnitReport' as const,
  unitType: 'Troop',
  unitNumber: 101,
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  totalSales: 140,
  totalOrders: 3,
  sellers: [
    {
      __typename: 'UnitSellerSummary' as const,
      profileId: 'profile-a',
      sellerName: MALICIOUS_SELLER_NAME,
      totalSales: 100,
      orderCount: 2,
      orders: [
        {
          __typename: 'UnitOrderDetail' as const,
          orderId: 'order-1',
          customerName: MALICIOUS_CUSTOMER_NAME,
          orderDate: '2025-02-01T00:00:00Z',
          totalAmount: 80,
          lineItems: [
            {
              __typename: 'LineItem' as const,
              productId: 'prod-1',
              productName: 'Caramel Corn',
              quantity: 4,
              pricePerUnitCents: 1000,
              subtotalCents: 4000,
            },
            {
              __typename: 'LineItem' as const,
              productId: 'prod-2',
              productName: 'Butter Corn',
              quantity: 4,
              pricePerUnitCents: 1000,
              subtotalCents: 4000,
            },
          ],
        },
        {
          __typename: 'UnitOrderDetail' as const,
          orderId: 'order-3',
          customerName: 'Repeat Customer',
          orderDate: '2025-02-03T00:00:00Z',
          totalAmount: 20,
          lineItems: [
            {
              __typename: 'LineItem' as const,
              productId: 'prod-1',
              productName: 'Caramel Corn',
              quantity: 2,
              pricePerUnitCents: 1000,
              subtotalCents: 2000,
            },
          ],
        },
      ],
    },
    {
      __typename: 'UnitSellerSummary' as const,
      profileId: 'profile-b',
      sellerName: SAFE_SELLER_NAME,
      totalSales: 40,
      orderCount: 1,
      orders: [
        {
          __typename: 'UnitOrderDetail' as const,
          orderId: 'order-2',
          customerName: 'Plain Customer',
          orderDate: '2025-02-02T00:00:00Z',
          totalAmount: 40,
          lineItems: [
            {
              __typename: 'LineItem' as const,
              productId: 'prod-1',
              productName: 'Caramel Corn',
              quantity: 2,
              pricePerUnitCents: 1000,
              subtotalCents: 2000,
            },
          ],
        },
      ],
    },
  ],
};

const EMPTY_UNIT_REPORT = {
  __typename: 'UnitReport' as const,
  unitType: 'Troop',
  unitNumber: 101,
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  totalSales: 0,
  totalOrders: 0,
  sellers: [],
};

// Sellers exist but hold no orders: the report renders, but there is no
// order/product data to export.
const NO_ORDER_DATA_REPORT = {
  __typename: 'UnitReport' as const,
  unitType: 'Troop',
  unitNumber: 101,
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  totalSales: 0,
  totalOrders: 1,
  sellers: [
    {
      __typename: 'UnitSellerSummary' as const,
      profileId: 'profile-a',
      sellerName: 'Scout Zero',
      totalSales: 0,
      orderCount: 1,
      orders: [],
    },
  ],
};

const UNIT_REPORT_VARIABLES = {
  unitType: TEST_CAMPAIGN.unitType,
  unitNumber: TEST_CAMPAIGN.unitNumber,
  city: TEST_CAMPAIGN.city,
  state: TEST_CAMPAIGN.state,
  campaignName: TEST_CAMPAIGN.campaignName,
  campaignYear: TEST_CAMPAIGN.campaignYear,
  catalogId: TEST_CAMPAIGN.catalogId,
};

// Campaign fixtures only need the fields the page reads; the mocks are data.
type CampaignFixture = {
  __typename: 'Campaign';
  campaignId: string;
  profileId: string;
  campaignName: string;
  campaignYear: number;
  catalogId: string;
  isActive: boolean;
  createdAt: string;
  updatedAt: string;
  unitType?: string;
  unitNumber?: number;
  city?: string;
  state?: string;
  totalOrders?: number;
  totalRevenueCents?: number;
};

function createMocks(
  report = UNIT_REPORT,
  campaigns: CampaignFixture[] = [TEST_CAMPAIGN],
  profiles = [TEST_PROFILE],
): MockedResponse[] {
  return [
    {
      request: {
        query: LIST_MY_PROFILES,
      },
      // The report auto-loads once a campaign is selected and refetches on
      // the Generate Report click, so every mock stays reusable.
      maxUsageCount: 5,
      result: () => ({
        data: {
          __typename: 'Query',
          listMyProfiles: {
            __typename: 'SellerProfileConnection',
            profiles,
            nextToken: null,
          },
        },
      }),
    },
    ...profiles.map((profile) => ({
      request: {
        query: LIST_CAMPAIGNS_BY_PROFILE,
        variables: { profileId: profile.profileId },
      },
      maxUsageCount: 5,
      result: () => ({
        data: {
          __typename: 'Query',
          listCampaignsByProfile: {
            __typename: 'CampaignConnection',
            campaigns,
            nextToken: null,
          },
        },
      }),
    })),
    {
      request: {
        query: GET_UNIT_REPORT,
        variables: UNIT_REPORT_VARIABLES,
      },
      maxUsageCount: 5,
      result: () => ({
        data: {
          __typename: 'Query',
          getUnitReport: report,
        },
      }),
    },
  ];
}

function renderPage(mocks: MockedResponse[]) {
  return render(
    <MockedProvider mocks={mocks}>
      <MemoryRouter initialEntries={['/campaign-reports']}>
        <Routes>
          <Route path="/campaign-reports" element={<CampaignReportsPage />} />
        </Routes>
      </MemoryRouter>
    </MockedProvider>,
  );
}

function rowsFromWorkbook(wb: XLSX.WorkBook, sheetName: string) {
  const ws = wb.Sheets[sheetName];
  if (!ws) {
    throw new Error(`Sheet "${sheetName}" not found in workbook`);
  }
  return XLSX.utils.sheet_to_json(ws, { header: 1, defval: '' }) as unknown[][];
}

/** Clicks Generate once the button is enabled; does not assume any view. */
async function clickGenerateButton(user: ReturnType<typeof userEvent.setup>) {
  const generateButton = await screen.findByRole('button', { name: /Generate Report/i });
  await waitFor(() => expect(generateButton).not.toBeDisabled());
  await user.click(generateButton);
}

/** Generates the report and waits for the default Unit Summary view. */
async function generateReport(user: ReturnType<typeof userEvent.setup>) {
  await clickGenerateButton(user);
  await screen.findByText('Unit Overview');
}

describe('CampaignReportsPage XLSX formula injection sanitization and report views', () => {
  test('seller report neutralizes formula-triggering seller names before writing', async () => {
    const user = userEvent.setup();
    renderPage(createMocks());
    await generateReport(user);

    await user.click(screen.getByRole('button', { name: /Seller Report/i }));
    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));

    await waitFor(() => expect(writeFileMock).toHaveBeenCalledTimes(1));
    const workbook = writeFileMock.mock.calls[0][0] as XLSX.WorkBook;
    expect(workbook).toBeDefined();

    const rows = rowsFromWorkbook(workbook, 'Seller Report');
    const sellerCell = rows[1][0];
    expect(sellerCell).toBe(`'${MALICIOUS_SELLER_NAME}`);
    expect(rows[0][0]).toBe('Scout Name');
    expect(rows[3][0]).toBe('Total');
  });

  test('order details report neutralizes formula-triggering seller and customer names', async () => {
    const user = userEvent.setup();
    renderPage(createMocks());
    await generateReport(user);

    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));

    await waitFor(() => expect(writeFileMock).toHaveBeenCalledTimes(1));
    const workbook = writeFileMock.mock.calls[0][0] as XLSX.WorkBook;
    expect(workbook).toBeDefined();

    const rows = rowsFromWorkbook(workbook, 'Order Details');
    const sellerCell = rows[1][0];
    const customerCell = rows[1][1];
    expect(sellerCell).toBe(`'${MALICIOUS_SELLER_NAME}`);
    expect(customerCell).toBe(`'${MALICIOUS_CUSTOMER_NAME}`);

    const safeRow = rows.find((row) => row[0] === SAFE_SELLER_NAME);
    expect(safeRow).toBeDefined();
    expect(safeRow![1]).toBe('Plain Customer');
  });

  test('renders zero-total campaign without NaN or %NaN in unit summary', async () => {
    const user = userEvent.setup();
    renderPage(createMocks(NO_ORDER_DATA_REPORT));
    await generateReport(user);

    expect(screen.queryByText(/NaN/i)).not.toBeInTheDocument();
    expect(screen.getByText('0.0%')).toBeInTheDocument();
  });

  test('renders empty state when the caller has no seller profiles', async () => {
    const mocks: MockedResponse[] = [
      {
        request: {
          query: LIST_MY_PROFILES,
        },
        maxUsageCount: 5,
        result: () => ({
          data: {
            __typename: 'Query',
            listMyProfiles: {
              __typename: 'SellerProfileConnection',
              profiles: [],
              nextToken: null,
            },
          },
        }),
      },
    ];

    renderPage(mocks);

    expect(
      await screen.findByText(/You don't have any seller profiles yet/i),
    ).toBeInTheDocument();
  });

  test('renders info alert when the selected profile has no active campaigns', async () => {
    renderPage(createMocks(UNIT_REPORT, [INACTIVE_CAMPAIGN]));

    expect(await screen.findByText(/This profile has no active campaigns yet/i)).toBeInTheDocument();
  });

  test('allows selecting a profile, picking a campaign, and switching views', async () => {
    const user = userEvent.setup();
    const mocks = createMocks(UNIT_REPORT, [TEST_CAMPAIGN, CAMPAIGN_WITHOUT_UNIT], [TEST_PROFILE, OTHER_PROFILE]);
    renderPage(mocks);

    // Two profiles: none is auto-selected; the campaign field stays hidden
    // until a profile is chosen.
    await screen.findByRole('combobox');
    expect(screen.queryByText(/This profile has no active campaigns yet/i)).not.toBeInTheDocument();

    fireEvent.mouseDown(screen.getByRole('combobox'));
    const profileOption = await screen.findByText('Scout Alpha');
    fireEvent.click(profileOption);

    // The campaign field appears once its query for the chosen profile resolves.
    await waitFor(() => expect(screen.getAllByRole('combobox')).toHaveLength(2));

    fireEvent.mouseDown(screen.getAllByRole('combobox')[1]);
    const plainOption = await screen.findByText('Spring Fundraiser 2025');

    // A campaign without a unit identity cannot generate a unit report.
    fireEvent.click(plainOption);
    const generateButton = screen.getByRole('button', { name: /Generate Report/i });
    expect(generateButton).toBeDisabled();

    // Clicking the disabled button must not kick off a report query.
    // (fireEvent bypasses jsdom's disabled-button pointer gating, which is
    // exactly the defensive-guard path createGenerateHandler must survive.)
    fireEvent.click(generateButton);
    expect(screen.queryByText('Unit Overview')).not.toBeInTheDocument();

    // Re-open the selector (the first menu closed) and pick the unit-identified
    // campaign.
    fireEvent.mouseDown(screen.getAllByRole('combobox')[1]);
    const unitOption = await screen.findByText('Troop 101 - Fall Fundraiser 2025');
    fireEvent.click(unitOption);

    await waitFor(() => expect(generateButton).not.toBeDisabled());
    await user.click(generateButton);
    await screen.findByText('Unit Overview');

    // Switch to Seller Report
    await user.click(screen.getByRole('button', { name: /Seller Report/i }));
    expect(screen.getByRole('heading', { name: /Seller Report/i })).toBeInTheDocument();

    // Switch to Order Details
    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    expect(screen.getByRole('heading', { name: /All Orders/i })).toBeInTheDocument();

    // Switch back to Unit Summary
    await user.click(screen.getByRole('button', { name: /Unit Summary/i }));
    expect(screen.getByText('Unit Overview')).toBeInTheDocument();
  });

  test('displays info alert when report has no sellers', async () => {
    const user = userEvent.setup();
    renderPage(createMocks(EMPTY_UNIT_REPORT));
    await clickGenerateButton(user);

    expect(await screen.findByText(/No sales data found for this unit in 2025/i)).toBeInTheDocument();
  });

  test('skips export when the report has no order data', async () => {
    const user = userEvent.setup();
    renderPage(createMocks(NO_ORDER_DATA_REPORT));
    await generateReport(user);

    await user.click(screen.getByRole('button', { name: /Seller Report/i }));
    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));
    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));

    expect(writeFileMock).not.toHaveBeenCalled();
    expect(screen.queryByText(/Failed to download/i)).not.toBeInTheDocument();
  });

  test('shows a snackbar when the seller report export fails', async () => {
    const user = userEvent.setup();
    const bookNewSpy = vi.spyOn(XLSX.utils, 'book_new').mockImplementation(() => {
      throw new Error('workbook build failed');
    });
    renderPage(createMocks());
    await generateReport(user);

    await user.click(screen.getByRole('button', { name: /Seller Report/i }));
    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));

    expect(await screen.findByText(/Failed to download Excel file/i)).toBeInTheDocument();
    bookNewSpy.mockRestore();
  });

  test('shows a snackbar when the order details export fails', async () => {
    const user = userEvent.setup();
    const bookNewSpy = vi.spyOn(XLSX.utils, 'book_new').mockImplementation(() => {
      throw new Error('workbook build failed');
    });
    renderPage(createMocks());
    await generateReport(user);

    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));

    expect(await screen.findByText(/Failed to download Excel file/i)).toBeInTheDocument();
    bookNewSpy.mockRestore();
  });

  test('displays error alert when report query fails', async () => {
    const mocks: MockedResponse[] = [
      {
        request: {
          query: LIST_MY_PROFILES,
        },
        maxUsageCount: 5,
        result: () => ({
          data: {
            __typename: 'Query',
            listMyProfiles: {
              __typename: 'SellerProfileConnection',
              profiles: [TEST_PROFILE],
              nextToken: null,
            },
          },
        }),
      },
      {
        request: {
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: TEST_PROFILE.profileId },
        },
        maxUsageCount: 5,
        result: () => ({
          data: {
            __typename: 'Query',
            listCampaignsByProfile: {
              __typename: 'CampaignConnection',
              campaigns: [TEST_CAMPAIGN],
              nextToken: null,
            },
          },
        }),
      },
      {
        request: {
          query: GET_UNIT_REPORT,
          variables: UNIT_REPORT_VARIABLES,
        },
        maxUsageCount: 5,
        error: new Error('Backend failed to generate report'),
      },
    ];

    renderPage(mocks);

    expect(await screen.findByText(/Error loading report: Backend failed to generate report/i)).toBeInTheDocument();
  });
});

describe('ReportsPage integer-cents money rendering', () => {
  const DB_CAMPAIGN_ID = 'CAMPAIGN#camp-1';

  const REPORT_ORDER = {
    __typename: 'Order' as const,
    orderId: 'order-1',
    profileId: 'profile-1',
    campaignId: DB_CAMPAIGN_ID,
    customerName: 'John Doe',
    customerPhone: '5550100123',
    customerAddress: {
      __typename: 'Address' as const,
      street: '123 Main St',
      city: 'Springfield',
      state: 'IL',
      zipCode: '62701',
    },
    orderDate: '2025-02-01T00:00:00Z',
    paymentMethod: 'Cash',
    lineItems: [
      {
        __typename: 'LineItem' as const,
        productId: 'prod-1',
        productName: 'Caramel Corn',
        quantity: 5,
        pricePerUnitCents: 600,
        subtotalCents: 3000,
      },
      {
        __typename: 'LineItem' as const,
        productId: 'prod-2',
        productName: 'Butter Corn',
        quantity: 3,
        pricePerUnitCents: 600,
        subtotalCents: 1800,
      },
    ],
    totalAmountCents: 4800,
    notes: null,
    createdAt: '2025-02-01T00:00:00Z',
    updatedAt: '2025-02-01T00:00:00Z',
    status: 'NEW' as const,
  };

  // No phone, no address, and only one of the two products: drives the
  // em-dash phone fallback, the '-' address cell, and the '-' quantity cell.
  const SPARSE_ORDER = {
    __typename: 'Order' as const,
    orderId: 'order-2',
    profileId: 'profile-1',
    campaignId: DB_CAMPAIGN_ID,
    customerName: 'Jane Roe',
    customerPhone: undefined,
    customerAddress: undefined,
    orderDate: '2025-02-02T00:00:00Z',
    paymentMethod: 'Cash',
    lineItems: [
      {
        __typename: 'LineItem' as const,
        productId: 'prod-1',
        productName: 'Butter Corn',
        quantity: 1,
        pricePerUnitCents: 600,
        subtotalCents: 600,
      },
    ],
    totalAmountCents: 600,
    notes: null,
    createdAt: '2025-02-02T00:00:00Z',
    updatedAt: '2025-02-02T00:00:00Z',
    status: 'NEW' as const,
  };

  // Address without a street: the cell renders only the city/state/zip line.
  const NO_STREET_ORDER = {
    __typename: 'Order' as const,
    orderId: 'order-3',
    profileId: 'profile-1',
    campaignId: DB_CAMPAIGN_ID,
    customerName: 'No Street',
    customerPhone: '5550100124',
    customerAddress: {
      __typename: 'Address' as const,
      city: 'Nowhere',
      state: 'OH',
      zipCode: '44001',
    },
    orderDate: '2025-02-03T00:00:00Z',
    paymentMethod: 'Cash',
    lineItems: [
      {
        __typename: 'LineItem' as const,
        productId: 'prod-1',
        productName: 'Caramel Corn',
        quantity: 1,
        pricePerUnitCents: 700,
        subtotalCents: 700,
      },
    ],
    totalAmountCents: 700,
    notes: null,
    createdAt: '2025-02-03T00:00:00Z',
    updatedAt: '2025-02-03T00:00:00Z',
    status: 'NEW' as const,
  };

  // Empty address object: nothing displayable at all, so the cell is '-'.
  const EMPTY_ADDRESS_ORDER = {
    __typename: 'Order' as const,
    orderId: 'order-4',
    profileId: 'profile-1',
    campaignId: DB_CAMPAIGN_ID,
    customerName: 'Empty Address',
    customerPhone: '5550100125',
    customerAddress: {},
    orderDate: '2025-02-04T00:00:00Z',
    paymentMethod: 'Cash',
    lineItems: [
      {
        __typename: 'LineItem' as const,
        productId: 'prod-1',
        productName: 'Caramel Corn',
        quantity: 2,
        pricePerUnitCents: 900,
        subtotalCents: 1800,
      },
    ],
    totalAmountCents: 900,
    notes: null,
    createdAt: '2025-02-04T00:00:00Z',
    updatedAt: '2025-02-04T00:00:00Z',
    status: 'NEW' as const,
  };

  function reportsPageMocks(orders: object[]): MockedResponse[] {
    return [
      {
        request: {
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: DB_CAMPAIGN_ID },
        },
        maxUsageCount: 5,
        result: () => ({
          data: {
            __typename: 'Query',
            listOrdersByCampaign: {
              __typename: 'OrderConnection',
              orders,
              nextToken: null,
            },
          },
        }),
      },
    ];
  }

  function renderReportsPage(mocks: MockedResponse[], initialEntries: string[] = ['/campaigns/camp-1/reports']) {
    return render(
      <MockedProvider mocks={mocks}>
        <MemoryRouter initialEntries={initialEntries}>
          <Routes>
            <Route path="/campaigns/:campaignId/reports" element={<ReportsPage />} />
            <Route path="/reports" element={<ReportsPage />} />
          </Routes>
        </MemoryRouter>
      </MockedProvider>,
    );
  }

  test('renders the order total from totalAmountCents via formatCents', async () => {
    renderReportsPage(reportsPageMocks([REPORT_ORDER]));

    expect(await screen.findByText('$48.00')).toBeInTheDocument();
    expect(screen.getByText('Caramel Corn')).toBeInTheDocument();
    expect(screen.getByText('(555) 010-0123')).toBeInTheDocument();
  });

  test('renders sparse orders with missing phone, address, and products', async () => {
    renderReportsPage(reportsPageMocks([REPORT_ORDER, SPARSE_ORDER, NO_STREET_ORDER, EMPTY_ADDRESS_ORDER]));

    expect(await screen.findByText('$48.00')).toBeInTheDocument();
    expect(screen.getByText('$6.00')).toBeInTheDocument();
    expect(screen.getByText('$7.00')).toBeInTheDocument();
    expect(screen.getByText('$9.00')).toBeInTheDocument();
    // formatPhoneNumber(undefined) -> em dash; an address with no street
    // still renders its city/state/zip line.
    expect(screen.getByText('—')).toBeInTheDocument();
    expect(screen.getByText('Nowhere OH 44001')).toBeInTheDocument();
    // '-' cells: sparse address + missing Caramel, no-street missing Butter,
    // empty address + missing Butter.
    expect(screen.getAllByText('-')).toHaveLength(5);
  });

  test('renders the empty-orders message and hides download buttons', async () => {
    renderReportsPage([]);

    expect(await screen.findByText(/No orders found for this campaign/i)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^CSV$/i })).not.toBeInTheDocument();
  });

  test('skips the orders query when the route carries no campaign id', async () => {
    renderReportsPage([], ['/reports']);

    expect(await screen.findByText(/No orders found for this campaign/i)).toBeInTheDocument();
  });

  test('CSV button downloads the orders report', async () => {
    const createObjectURL = vi.fn(() => 'blob:mock-url');
    const revokeObjectURL = vi.fn();
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    renderReportsPage(reportsPageMocks([REPORT_ORDER]));
    const csvButton = await screen.findByRole('button', { name: /^CSV$/i });
    await userEvent.click(csvButton);

    expect(createObjectURL).toHaveBeenCalledWith(expect.any(Blob));
    expect(clickSpy).toHaveBeenCalled();
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-url');
  });

  test('XLSX button writes the orders workbook', async () => {
    renderReportsPage(reportsPageMocks([REPORT_ORDER]));
    const xlsxButton = await screen.findByRole('button', { name: /^XLSX$/i });
    await userEvent.click(xlsxButton);

    await waitFor(() => expect(writeFileMock).toHaveBeenCalledTimes(1));
    expect(writeFileMock).toHaveBeenCalledWith(expect.anything(), 'campaign-camp-1.xlsx');
  });

  test('shows a snackbar when the XLSX download fails', async () => {
    vi.spyOn(XLSX.utils, 'aoa_to_sheet').mockImplementation(() => {
      throw new Error('sheet build failed');
    });

    renderReportsPage(reportsPageMocks([REPORT_ORDER]));
    const xlsxButton = await screen.findByRole('button', { name: /^XLSX$/i });
    await userEvent.click(xlsxButton);

    expect(await screen.findByText(/Failed to download Excel file/i)).toBeInTheDocument();
  });

  test('mobile viewport shows the desktop warning and toggles the order table', async () => {
    // The shared setup polyfills matchMedia with matches:false (desktop);
    // flip it for this render so useMediaQuery(down('md')) reports mobile.
    const originalMatchMedia = window.matchMedia;
    window.matchMedia = (query: string) => ({
      matches: true,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => true,
    });

    try {
      renderReportsPage(reportsPageMocks([REPORT_ORDER]));

      expect(await screen.findByText(/designed for desktop viewing/i)).toBeInTheDocument();
      // Mobile starts collapsed; the order table is hidden until expanded.
      expect(screen.queryByText('$48.00')).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: /^Show Order Table$/i }));
      expect(await screen.findByText('$48.00')).toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: /^Hide Order Table$/i }));
      expect(screen.queryByText('$48.00')).not.toBeInTheDocument();
    } finally {
      window.matchMedia = originalMatchMedia;
    }
  });
});
