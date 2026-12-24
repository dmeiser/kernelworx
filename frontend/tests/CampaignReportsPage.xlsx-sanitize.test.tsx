/**
 * CampaignReportsPage report views and workbook sanitization on the browser path
 * (delivery checklist §8.2.6, `WEB-MIG-01`).
 *
 * The page assembles Unit Summary, Seller Report and Order Details from the
 * caller's own reads (`listMyProfiles`/`listMyShares`, `listCampaignsByProfile`,
 * `listOrdersByCampaign`). These tests drive the page over those reads and parse
 * the workbook bytes it hands the browser, so formula neutralization and the
 * totals row are checked on the file itself, and no `getUnitReport` read is made.
 */

import '@testing-library/jest-dom';
import { describe, test, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { CampaignReportsPage } from '../src/pages/CampaignReportsPage';
import { LIST_MY_SHARED_CAMPAIGNS } from '../src/lib/graphql';
import { parseWorkbookRows } from './reportFixtures/artifactReaders';

const MALICIOUS_SELLER_NAME = '=HYPERLINK("http://evil.example","Scout Alpha")';
const MALICIOUS_CUSTOMER_NAME = '@SUM(A:A)';
const SAFE_SELLER_NAME = 'Scout Beta';

const TEST_CAMPAIGN = {
  __typename: 'SharedCampaign' as const,
  sharedCampaignCode: 'shared-abc',
  catalogId: 'catalog-1',
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  startDate: '2025-01-01',
  endDate: '2025-12-31',
  unitType: 'Troop',
  unitNumber: 101,
  city: 'Springfield',
  state: 'IL',
  createdBy: 'owner-1',
  createdByName: 'Owner One',
  creatorMessage: '',
  description: 'Annual popcorn sale',
  isActive: true,
  createdAt: '2025-01-01T00:00:00Z',
};

const SECOND_CAMPAIGN = {
  ...TEST_CAMPAIGN,
  sharedCampaignCode: 'shared-xyz',
  catalogId: 'catalog-2',
  campaignName: 'Spring Fundraiser',
  unitType: 'Pack',
  unitNumber: 202,
  description: '',
};

const PROFILES = [
  {
    __typename: 'Profile' as const,
    profileId: 'PROFILE#profile-a',
    ownerAccountId: 'owner-1',
    sellerName: MALICIOUS_SELLER_NAME,
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
  {
    __typename: 'Profile' as const,
    profileId: 'PROFILE#profile-b',
    ownerAccountId: 'owner-1',
    sellerName: SAFE_SELLER_NAME,
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
];

const scopedCampaign = (profileId: string, id: string, overrides: Record<string, unknown> = {}) => ({
  __typename: 'Campaign' as const,
  campaignId: id,
  profileId,
  unitType: 'Troop',
  unitNumber: 101,
  city: 'Springfield',
  state: 'IL',
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  catalogId: 'catalog-1',
  isActive: true,
  ...overrides,
});

const line = (id: string, name: string, quantity: number, price: number) => ({
  __typename: 'LineItem' as const,
  productId: id,
  productName: name,
  quantity,
  pricePerUnit: price,
  subtotal: quantity * price,
});

const order = (id: string, profileId: string, campaignId: string, customerName: string, totalAmount: number, lineItems: unknown[]) => ({
  __typename: 'Order' as const,
  orderId: id,
  profileId,
  campaignId,
  customerName,
  customerPhone: '555-0100',
  customerAddress: null,
  orderDate: '2025-02-01T00:00:00Z',
  paymentMethod: 'CASH',
  notes: null,
  status: 'NEW',
  totalAmount,
  lineItems,
});

interface FixtureOptions {
  profiles?: typeof PROFILES;
  sharedCampaigns?: typeof TEST_CAMPAIGN[];
  ordersByCampaign?: Record<string, unknown[]>;
  campaigns?: Record<string, { campaignId: string }[]>;
  failOrders?: boolean;
  deferCampaigns?: Record<string, Promise<void>>;
  shouldDeferCampaigns?: () => boolean;
}

/** A real ApolloClient over an ApolloLink that answers from the fixture records. */
function browserClient(options: FixtureOptions = {}, asked: string[] = []): ApolloClient {
  const answers: Record<string, (v: Record<string, unknown>) => Record<string, unknown>> = {
    ListMySharedCampaigns: () => ({ listMySharedCampaigns: options.sharedCampaigns ?? [TEST_CAMPAIGN] }),
    ListMyProfiles: () => ({ listMyProfiles: { profiles: options.profiles ?? PROFILES, nextToken: null } }),
    ListMySharesSummary: () => ({ listMyShares: [] }),
    ListCampaignsByProfile: (v) => ({
      listCampaignsByProfile: { campaigns: options.campaigns?.[String(v.profileId)] ?? [], nextToken: null },
    }),
    GetProfileAccess: (v) => ({
      getProfile: { profileId: String(v.profileId) },
    }),
    ListOrdersByCampaign: (v) => ({
      listOrdersByCampaign: { orders: options.ordersByCampaign?.[String(v.campaignId)] ?? [], nextToken: null },
    }),
    GetCampaignAccess: (v) => ({
      getCampaign:
        Object.values(options.campaigns ?? {})
          .flat()
          .find((campaign) => campaign.campaignId === v.campaignId) ?? null,
    }),
  };
  const deferMap = options.deferCampaigns ?? {};
  const shouldDefer = options.shouldDeferCampaigns ?? (() => true);
  const deferredWait = (name: string, profileId: unknown): Promise<void> =>
    name === 'ListCampaignsByProfile' && shouldDefer() ? (deferMap[String(profileId)] ?? Promise.resolve()) : Promise.resolve();
  const link = new ApolloLink((operation) => {
    const name = String(operation.operationName);
    const variables = operation.variables;
    asked.push(name);
    if (name === 'ListOrdersByCampaign' && options.failOrders) {
      return new Observable((observer) => {
        observer.error(Object.assign(new Error('Backend failed to generate report'), { extensions: { code: 'INTERNAL_SERVER_ERROR' } }));
      });
    }
    const answer = answers[name] ?? (() => ({}));
    return new Observable((observer) => {
      void deferredWait(name, variables.profileId).then(() => {
        observer.next({ data: answer(variables) });
        observer.complete();
      });
    });
  });
  return new ApolloClient({ link, cache: new InMemoryCache() });
}

const defaultOrders = {
  'CAMPAIGN#a-fall': [order('ORDER#order-1', 'PROFILE#profile-a', 'CAMPAIGN#a-fall', MALICIOUS_CUSTOMER_NAME, 80, [
    line('prod-1', 'Caramel Corn', 4, 10),
    line('prod-2', 'Butter Corn', 4, 10),
  ])],
  'CAMPAIGN#b-fall': [order('ORDER#order-2', 'PROFILE#profile-b', 'CAMPAIGN#b-fall', 'Plain Customer', 40, [
    line('prod-1', 'Caramel Corn', 4, 10),
  ])],
};

/**
 * Fixture records that push the assembled report past the WORK-621 budgets.
 * Row fixture: enough orders that Order Details' rows (allOrders + 2) exceed
 * REPORT_MAX_ROWS, so the section renders an OversizeNotice instead of a matrix.
 * Column fixture: one order spanning 120 distinct products, so both Seller
 * Report and Order Details columns (products + 3) exceed REPORT_MAX_COLUMNS and
 * both sections guard.
 */
const rowBudgetOrders = {
  'CAMPAIGN#a-fall': Array.from({ length: 5_001 }, (_, index) =>
    order(`ORDER#bulk-${String(index)}`, 'PROFILE#profile-a', 'CAMPAIGN#a-fall', `Buyer ${String(index)}`, 10, [
      line('prod-1', 'Kettle Corn', 1, 10),
    ]),
  ),
};
const columnBudgetOrders = {
  'CAMPAIGN#a-fall': [
    order('ORDER#wide', 'PROFILE#profile-a', 'CAMPAIGN#a-fall', 'Wide Buyer', 1_200,
      Array.from({ length: 120 }, (_, index) => line(`prod-${String(index)}`, `Product ${String(index)}`, 1, 10)),
    ),
  ],
};

function renderPage(client: ApolloClient) {
  return render(
    <ApolloProvider client={client}>
      <MemoryRouter initialEntries={['/reports']}>
        <Routes>
          <Route path="/reports" element={<CampaignReportsPage />} />
        </Routes>
      </MemoryRouter>
    </ApolloProvider>,
  );
}

/** Capture the workbook bytes and download name the page hands the browser. */
function captureWorkbook(): { bytes: () => ArrayBuffer; names: string[] } {
  let buffer = new ArrayBuffer(0);
  class FakeBlob {
    constructor(parts: ArrayBuffer[]) {
      [buffer] = parts;
    }
  }
  const names: string[] = [];
  vi.stubGlobal('Blob', FakeBlob);
  vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:captured'), revokeObjectURL: vi.fn() });
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    names.push(this.download);
  });
  return { bytes: () => buffer, names };
}

async function generate(user: ReturnType<typeof userEvent.setup>): Promise<void> {
  const button = await screen.findByRole('button', { name: /Generate Report/i });
  await waitFor(() => expect(button).not.toBeDisabled());
  await user.click(button);
  await screen.findByText('Unit Overview');
}

describe('CampaignReportsPage browser reports and workbook sanitization', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  test('WEB-MIG-01: builds Unit Summary, Seller Report and Order Details from raw reads with no getUnitReport call', async () => {
    const asked: string[] = [];
    const user = userEvent.setup();
    renderPage(browserClient({ campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')], 'PROFILE#profile-b': [scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall')] }, ordersByCampaign: defaultOrders }, asked));

    await generate(user);
    expect(screen.getByText(MALICIOUS_SELLER_NAME)).toBeInTheDocument();
    expect(screen.getByText('$120.00 Total Sales')).toBeInTheDocument();
    expect(asked).not.toContain('GetUnitReport');

    await user.click(screen.getByRole('button', { name: /Seller Report/i }));
    expect(screen.getByRole('heading', { name: /Seller Report/i })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    expect(screen.getByRole('heading', { name: /All Orders/i })).toBeInTheDocument();
    expect(screen.getByText(MALICIOUS_CUSTOMER_NAME)).toBeInTheDocument();
  });

  test('seller report workbook neutralizes formula-triggering seller names and keeps totals', async () => {
    const download = captureWorkbook();
    const user = userEvent.setup();
    renderPage(browserClient({
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')], 'PROFILE#profile-b': [scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall')] },
      ordersByCampaign: defaultOrders,
    }));

    await generate(user);
    await user.click(screen.getByRole('button', { name: /Seller Report/i }));
    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));

    await waitFor(() => expect(download.names).toEqual(['Troop_101_Fall Fundraiser_2025_Seller_Report.xlsx']));
    const rows = await parseWorkbookRows(download.bytes());
    expect(rows[0]).toEqual(['Scout Name', 'Butter Corn', 'Caramel Corn', 'Total Items', 'Total Sales']);
    expect(rows[1][0]).toBe(`'${MALICIOUS_SELLER_NAME}`);
    expect(rows.at(-1)).toEqual(['Total', 4, 8, 12, 120]);
  });

  test('order details workbook neutralizes formula-triggering seller and customer names', async () => {
    const download = captureWorkbook();
    const user = userEvent.setup();
    renderPage(browserClient({
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')], 'PROFILE#profile-b': [scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall')] },
      ordersByCampaign: defaultOrders,
    }));

    await generate(user);
    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));

    await waitFor(() => expect(download.names).toEqual(['Troop_101_Fall Fundraiser_2025_Order_Details.xlsx']));
    const rows = await parseWorkbookRows(download.bytes());
    expect(rows[1][0]).toBe(`'${MALICIOUS_SELLER_NAME}`);
    expect(rows[1][1]).toBe(`'${MALICIOUS_CUSTOMER_NAME}`);
    expect(rows.find((row) => row[0] === SAFE_SELLER_NAME)?.[1]).toBe('Plain Customer');
    expect(rows.at(-1)?.at(-1)).toBe(120);
  });

  test('renders a zero-total campaign without NaN or %NaN in the unit summary', async () => {
    const user = userEvent.setup();
    renderPage(browserClient({
      profiles: [PROFILES[0]],
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')] },
      ordersByCampaign: { 'CAMPAIGN#a-fall': [order('ORDER#zero', 'PROFILE#profile-a', 'CAMPAIGN#a-fall', 'Zero Buyer', 0, [line('prod-1', 'Caramel Corn', 1, 0)])] },
    }));

    await generate(user);
    expect(screen.queryByText(/NaN/i)).not.toBeInTheDocument();
    expect(screen.getByText('0.0%')).toBeInTheDocument();
  });

  test('renders the empty state when no active shared campaigns exist', async () => {
    renderPage(browserClient({ sharedCampaigns: [] }));
    expect(await screen.findByText(/You don't have any active shared campaigns yet/i)).toBeInTheDocument();
  });

  test('allows selecting between shared campaigns and switching views', async () => {
    const user = userEvent.setup();
    renderPage(browserClient({
      sharedCampaigns: [TEST_CAMPAIGN, SECOND_CAMPAIGN],
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')], 'PROFILE#profile-b': [scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall')] },
      ordersByCampaign: defaultOrders,
    }));

    await screen.findByText('Select Shared Campaign');
    await user.click(await screen.findByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Troop 101 - Fall Fundraiser 2025/i }));
    await generate(user);
    await user.click(screen.getByRole('button', { name: /Unit Summary/i }));
    expect(screen.getByText('Unit Overview')).toBeInTheDocument();
  });

  test('hides the previous campaign report while a newly selected campaign request is pending, then renders the new unit', async () => {
    const user = userEvent.setup();
    let releasePack = () => {};
    const packGate = new Promise<void>((resolve) => { releasePack = resolve; });
    let deferPack = false;
    const client = browserClient({
      sharedCampaigns: [TEST_CAMPAIGN, SECOND_CAMPAIGN],
      campaigns: {
        'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')],
        'PROFILE#profile-b': [
          scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall'),
          scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-spring', {
            unitType: 'Pack',
            unitNumber: 202,
            campaignName: 'Spring Fundraiser',
            catalogId: 'catalog-2',
          }),
        ],
      },
      ordersByCampaign: {
        ...defaultOrders,
        'CAMPAIGN#b-spring': [order('ORDER#order-3', 'PROFILE#profile-b', 'CAMPAIGN#b-spring', 'Pack Customer', 55, [
          line('prod-1', 'Caramel Corn', 5, 11),
        ])],
      },
      deferCampaigns: { 'PROFILE#profile-b': packGate },
      shouldDeferCampaigns: () => deferPack,
    });
    renderPage(client);

    await screen.findByText('Select Shared Campaign');
    await user.click(await screen.findByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Troop 101 - Fall Fundraiser 2025/i }));
    await generate(user);
    expect(screen.getByText('$120.00 Total Sales')).toBeInTheDocument();

    deferPack = true;
    await user.click(screen.getByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Pack 202 - Spring Fundraiser 2025/i }));
    // Pack 202's ListCampaignsByProfile is still pending: the old unit's totals
    // and export controls must be gone while the new request is in flight.
    await waitFor(() => expect(screen.getByRole('button', { name: /Generating/i })).toBeDisabled());
    expect(screen.queryByText('$120.00 Total Sales')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Export to Excel/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/No sales data found/i)).not.toBeInTheDocument();

    releasePack();
    expect(await screen.findByText('$55.00 Total Sales')).toBeInTheDocument();
    expect(screen.queryByText('$120.00 Total Sales')).not.toBeInTheDocument();
    expect(screen.queryByText(/No sales data found/i)).not.toBeInTheDocument();
  });

  test('clears the selection during a pending load and discards the late report', async () => {
    const user = userEvent.setup();
    let releasePack = () => {};
    const packGate = new Promise<void>((resolve) => { releasePack = resolve; });
    let deferPack = false;
    const client = browserClient({
      sharedCampaigns: [TEST_CAMPAIGN, SECOND_CAMPAIGN],
      campaigns: {
        'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')],
        'PROFILE#profile-b': [
          scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall'),
          scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-spring', {
            unitType: 'Pack',
            unitNumber: 202,
            campaignName: 'Spring Fundraiser',
            catalogId: 'catalog-2',
          }),
        ],
      },
      ordersByCampaign: {
        ...defaultOrders,
        'CAMPAIGN#b-spring': [order('ORDER#order-3', 'PROFILE#profile-b', 'CAMPAIGN#b-spring', 'Pack Customer', 55, [
          line('prod-1', 'Caramel Corn', 5, 11),
        ])],
      },
      deferCampaigns: { 'PROFILE#profile-b': packGate },
      shouldDeferCampaigns: () => deferPack,
    });
    renderPage(client);

    await screen.findByText('Select Shared Campaign');
    await user.click(await screen.findByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Troop 101 - Fall Fundraiser 2025/i }));
    await generate(user);
    deferPack = true;
    await user.click(screen.getByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Pack 202 - Spring Fundraiser 2025/i }));
    await waitFor(() => expect(screen.getByRole('button', { name: /Generating/i })).toBeDisabled());

    // Clearing the shared selection mid-load returns the page to idle; the late
    // Pack 202 response must not publish a report for a deselected campaign.
    client.writeQuery({ query: LIST_MY_SHARED_CAMPAIGNS, data: { listMySharedCampaigns: [] } });
    expect(await screen.findByText(/You don't have any active shared campaigns yet/i)).toBeInTheDocument();
    releasePack();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText('Unit Overview')).not.toBeInTheDocument();
    expect(screen.queryByText('$120.00 Total Sales')).not.toBeInTheDocument();
    expect(screen.queryByText('$55.00 Total Sales')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Export to Excel/i })).not.toBeInTheDocument();
  });

  test('renders the legacy Unit Overview tiles and Top Sellers columns with exact formatted values', async () => {
    const user = userEvent.setup();
    renderPage(browserClient({
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')], 'PROFILE#profile-b': [scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall')] },
      ordersByCampaign: defaultOrders,
    }));

    await screen.findByText('Select Shared Campaign');
    await user.click(await screen.findByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Troop 101 - Fall Fundraiser 2025/i }));
    await generate(user);
    await user.click(screen.getByRole('button', { name: /Unit Summary/i }));

    // Independent browser expectations: tile labels, Top Sellers columns and formatted
    // cells (Scout Alpha 8 items / $80.00, Scout Beta 4 items / $40.00).
    expect(screen.getByText('Unit Overview')).toBeInTheDocument();
    const expectedTiles: [string, string][] = [
      ['Total Sellers', '2'],
      ['Total Orders', '2'],
      ['Total Items', '12'],
      ['Total Sales', '$120.00'],
      ['Avg per Seller', '$60.00'],
    ];
    for (const [label, value] of expectedTiles) {
      const heading = screen.getByText(label);
      expect(heading).toBeInTheDocument();
      expect(heading.nextElementSibling).toHaveTextContent(value);
    }

    const topSellers = screen.getByText('Top Sellers').parentElement as HTMLElement;
    expect(Array.from(topSellers.querySelectorAll('thead th')).map((th) => th.textContent)).toEqual([
      'Rank', 'Seller', 'Items', 'Sales', '% of Total',
    ]);
    const rows = Array.from(topSellers.querySelectorAll('tbody tr')).map((tr) =>
      Array.from(tr.querySelectorAll('td')).map((td) => td.textContent),
    );
    expect(rows).toEqual([
      ['1', MALICIOUS_SELLER_NAME, '8', '$80.00', '66.7%'],
      ['2', SAFE_SELLER_NAME, '4', '$40.00', '33.3%'],
    ]);
  });

  test('shows the info alert when the unit has no sellers with sales', async () => {
    const user = userEvent.setup();
    renderPage(browserClient({ profiles: [], ordersByCampaign: {} }));
    const button = await screen.findByRole('button', { name: /Generate Report/i });
    await waitFor(() => expect(button).not.toBeDisabled());
    await user.click(button);
    expect(await screen.findByText(/No sales data found for this unit in 2025/i)).toBeInTheDocument();
  });

  test('shows the error alert when a raw read fails', async () => {
    const asked: string[] = [];
    renderPage(browserClient({
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')] },
      failOrders: true,
    }, asked));
    expect(await screen.findByText(/Error loading report:/i)).toHaveTextContent('Backend failed to generate report');
    expect(asked).not.toContain('GetUnitReport');
  });

  test('guards Order Details against the row budget and surfaces the budget message on export', async () => {
    const user = userEvent.setup();
    renderPage(browserClient({
      profiles: [PROFILES[0]],
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')] },
      ordersByCampaign: rowBudgetOrders,
    }));

    await generate(user);
    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    // The guard renders an OversizeNotice instead of the matrix.
    expect(await screen.findByTestId('order-details-oversize')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByText('Buyer 0')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Export to Excel/i }));
    // writeSharedCampaignWorkbook refuses with ReportBudgetError; handler shows the export budget message.
    await waitFor(() => expect(screen.getByText(/too large to export/i)).toBeInTheDocument());
  });

  test('guards both Seller Report and Order Details against the column budget', async () => {
    const user = userEvent.setup();
    renderPage(browserClient({
      profiles: [PROFILES[0]],
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')] },
      ordersByCampaign: columnBudgetOrders,
    }));

    await generate(user);
    await user.click(screen.getByRole('button', { name: /Seller Report/i }));
    expect(await screen.findByTestId('seller-report-oversize')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByText(MALICIOUS_SELLER_NAME)).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    expect(await screen.findByTestId('order-details-oversize')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(screen.queryByText('Wide Buyer')).not.toBeInTheDocument();
  });
});
