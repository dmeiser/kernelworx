import '@testing-library/jest-dom';
import { describe, test, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { ApolloClient, ApolloLink, InMemoryCache, Observable } from '@apollo/client';
import { ApolloProvider } from '@apollo/client/react';
import { CampaignReportsPage } from '../src/pages/CampaignReportsPage';
import { formatCurrency } from '../src/lib/api-utils';
import * as legacyTables from '../src/lib/sharedCampaignReportTables';
import * as legacySummary from '../src/lib/sharedCampaignUnitSummary';

vi.mock('../src/lib/sharedCampaignReportTables', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/sharedCampaignReportTables')>();
  return {
    ...actual,
    sharedCampaignRenderedTable: vi.fn(actual.sharedCampaignRenderedTable),
  };
});

vi.mock('../src/lib/sharedCampaignUnitSummary', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/lib/sharedCampaignUnitSummary')>();
  return {
    ...actual,
    averageSalesPerSeller: vi.fn(actual.averageSalesPerSeller),
    sharedCampaignScopeLabel: vi.fn(actual.sharedCampaignScopeLabel),
    sharedCampaignTopSellers: vi.fn(actual.sharedCampaignTopSellers),
    sellerItemCount: vi.fn(actual.sellerItemCount),
    sellerShareOfTotal: vi.fn(actual.sellerShareOfTotal),
  };
});

const FORMULA_SELLER_NAME = '=Scout Alpha';
const PLAIN_SELLER_NAME = 'Scout Beta';

const SHARED_CAMPAIGN = {
  __typename: 'SharedCampaign' as const,
  sharedCampaignCode: 'shared-dry',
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
  description: '',
  isActive: true,
  createdAt: '2025-01-01T00:00:00Z',
};

const PROFILES = [
  {
    __typename: 'Profile' as const,
    profileId: 'PROFILE#profile-a',
    ownerAccountId: 'owner-1',
    sellerName: FORMULA_SELLER_NAME,
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
  {
    __typename: 'Profile' as const,
    profileId: 'PROFILE#profile-b',
    ownerAccountId: 'owner-1',
    sellerName: PLAIN_SELLER_NAME,
    isOwner: true,
    permissions: ['READ', 'WRITE'],
  },
];

const scopedCampaign = (profileId: string, campaignId: string) => ({
  __typename: 'Campaign' as const,
  campaignId,
  profileId,
  unitType: 'Troop',
  unitNumber: 101,
  city: 'Springfield',
  state: 'IL',
  campaignName: 'Fall Fundraiser',
  campaignYear: 2025,
  catalogId: 'catalog-1',
  isActive: true,
});

const line = (id: string, name: string, quantity: number, price: number) => ({
  __typename: 'LineItem' as const,
  productId: id,
  productName: name,
  quantity,
  pricePerUnit: price,
  subtotal: Number((quantity * price).toFixed(2)),
});

const order = (
  orderId: string,
  profileId: string,
  campaignId: string,
  customerName: string,
  totalAmount: number,
  lineItems: unknown[],
) => ({
  __typename: 'Order' as const,
  orderId,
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

const ORDERS_BY_CAMPAIGN: Record<string, unknown[]> = {
  'CAMPAIGN#a-fall': [
    order('ORDER#order-1', 'PROFILE#profile-a', 'CAMPAIGN#a-fall', 'Buyer One', 20.0, [
      line('prod-caramel', 'Caramel', 1, 12.34),
      line('prod-butter', 'Butter', 1, 7.66),
    ]),
    order('ORDER#order-2', 'PROFILE#profile-a', 'CAMPAIGN#a-fall', 'Buyer Two', 12.34, [
      line('prod-caramel', 'Caramel', 1, 12.34),
    ]),
  ],
  'CAMPAIGN#b-fall': [
    order('ORDER#order-3', 'PROFILE#profile-b', 'CAMPAIGN#b-fall', 'Buyer Three', 12.34, [
      line('prod-caramel', 'Caramel', 1, 12.34),
    ]),
  ],
};

function fixtureClient(): ApolloClient {
  const answers: Record<string, (v: Record<string, unknown>) => Record<string, unknown>> = {
    ListMySharedCampaigns: () => ({ listMySharedCampaigns: [SHARED_CAMPAIGN] }),
    ListMyProfiles: () => ({ listMyProfiles: { profiles: PROFILES, nextToken: null } }),
    ListMyShares: () => ({ listMyShares: [] }),
    ListCampaignsByProfile: (v) => ({
      listCampaignsByProfile: {
        campaigns:
          v.profileId === 'PROFILE#profile-a'
            ? [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')]
            : [scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall')],
        nextToken: null,
      },
    }),
    GetProfileAccess: (v) => ({ getProfile: { profileId: String(v.profileId) } }),
    ListOrdersByCampaign: (v) => ({
      listOrdersByCampaign: { orders: ORDERS_BY_CAMPAIGN[String(v.campaignId)] ?? [], nextToken: null },
    }),
    GetCampaignAccess: (v) => ({
      getCampaign: { campaignId: String(v.campaignId) },
    }),
  };
  const link = new ApolloLink(
    (operation) =>
      new Observable((observer) => {
        const answer = answers[String(operation.operationName)];
        observer.next({ data: answer ? answer(operation.variables) : {} });
        observer.complete();
      }),
  );
  return new ApolloClient({ link, cache: new InMemoryCache() });
}

async function renderGeneratedReport(user: ReturnType<typeof userEvent.setup>) {
  render(
    <ApolloProvider client={fixtureClient()}>
      <MemoryRouter initialEntries={['/reports']}>
        <Routes>
          <Route path="/reports" element={<CampaignReportsPage />} />
        </Routes>
      </MemoryRouter>
    </ApolloProvider>,
  );
  const button = await screen.findByRole('button', { name: /Generate Report/i });
  await waitFor(() => expect(button).not.toBeDisabled());
  await user.click(button);
  await screen.findByText('Unit Overview');
}

function screenResultsForTables() {
  const mocked = vi.mocked(legacyTables.sharedCampaignRenderedTable);
  return mocked.mock.calls
    .map(([, surface], index) => ({ surface, result: mocked.mock.results[index]?.value }))
    .filter((entry) => entry.surface === 'screen')
    .map(
      (entry) =>
        entry.result as { header: (string | number)[]; rows: (string | number)[][]; totalsRow: (string | number)[] },
    );
}

function formattedRow(cells: readonly (string | number)[]) {
  return cells.map((cell, index) => (index === cells.length - 1 ? formatCurrency(Number(cell)) : String(cell)));
}

describe('CampaignReportsPage shared legacy report helpers', () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  test('Unit Summary renders from SharedCampaignUnitReport through the shared summary helpers', async () => {
    const user = userEvent.setup();
    await renderGeneratedReport(user);

    expect(vi.mocked(legacySummary.averageSalesPerSeller)).toHaveBeenCalled();
    const summary = vi.mocked(legacySummary.averageSalesPerSeller).mock.calls[0][0];
    expect(summary.totalSalesCents).toBe(4468);

    const title = screen.getByText(legacySummary.sharedCampaignScopeLabel(summary));
    expect(title).toHaveTextContent('Troop 101 - Fall Fundraiser 2025');
    expect(vi.mocked(legacySummary.sharedCampaignScopeLabel)).toHaveBeenCalledWith(summary);
    expect(screen.getByText('$44.68 Total Sales')).toBeInTheDocument();

    const expectedTiles: [string, string][] = [
      ['Total Sellers', '2'],
      ['Total Orders', '3'],
      ['Total Items', '4'],
      ['Total Sales', '$44.68'],
      ['Avg per Seller', formatCurrency(legacySummary.averageSalesPerSeller(summary))],
    ];
    for (const [label, value] of expectedTiles) {
      expect(screen.getByText(label).nextElementSibling).toHaveTextContent(value);
    }

    expect(vi.mocked(legacySummary.sharedCampaignTopSellers)).toHaveBeenCalledWith(summary);
    expect(vi.mocked(legacySummary.sellerItemCount)).toHaveBeenCalled();
    expect(vi.mocked(legacySummary.sellerShareOfTotal)).toHaveBeenCalled();
    const topSellers = screen.getByText('Top Sellers').parentElement as HTMLElement;
    const rows = Array.from(topSellers.querySelectorAll('tbody tr')).map((tr) =>
      Array.from(tr.querySelectorAll('td')).map((td) => td.textContent),
    );
    expect(rows).toEqual([
      ['1', FORMULA_SELLER_NAME, '3', '$32.34', '72.4%'],
      ['2', PLAIN_SELLER_NAME, '1', '$12.34', '27.6%'],
    ]);
  });

  test('Seller Report and Order Details render the shared sharedCampaignRenderedTable screen surface', async () => {
    const user = userEvent.setup();
    await renderGeneratedReport(user);

    await user.click(screen.getByRole('button', { name: /Seller Report/i }));
    const [sellerScreen] = screenResultsForTables();
    expect(sellerScreen).toBeDefined();
    if (!sellerScreen) return;

    const sellerHeading = screen.getByRole('heading', { name: 'Seller Report' });
    const sellerTableElement = sellerHeading.closest('.MuiPaper-root')?.querySelector('table') as HTMLTableElement;
    expect(Array.from(sellerTableElement.querySelectorAll('thead th')).map((th) => th.textContent)).toEqual(
      sellerScreen.header,
    );
    expect(sellerScreen.header[0]).toBe('Scout');

    const sellerBodyRows = Array.from(sellerTableElement.querySelectorAll('tbody tr')).map((tr) =>
      Array.from(tr.querySelectorAll('td')).map((td) => td.textContent),
    );
    expect(sellerBodyRows).toEqual([...sellerScreen.rows.map(formattedRow), formattedRow(sellerScreen.totalsRow)]);
    expect(sellerBodyRows[0][0]).toBe(FORMULA_SELLER_NAME);
    expect(screen.queryByText(`'${FORMULA_SELLER_NAME}`)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Order Details/i }));
    await screen.findByRole('heading', { name: 'All Orders' });
    const orderScreen = screenResultsForTables().find((view) => view.header[1] === 'Customer');
    expect(orderScreen).toBeDefined();
    if (!orderScreen) return;

    const ordersHeading = screen.getByRole('heading', { name: 'All Orders' });
    const orderTableElement = ordersHeading.closest('.MuiPaper-root')?.querySelector('table') as HTMLTableElement;
    expect(Array.from(orderTableElement.querySelectorAll('thead th')).map((th) => th.textContent)).toEqual(
      orderScreen.header,
    );

    const orderBodyRows = Array.from(orderTableElement.querySelectorAll('tbody tr')).map((tr) =>
      Array.from(tr.querySelectorAll('td')).map((td) => td.textContent),
    );
    expect(orderBodyRows).toEqual([
      ...orderScreen.rows.map(formattedRow),
      [
        'Total',
        ...orderScreen.totalsRow.slice(2, -1).map(String),
        formatCurrency(Number(orderScreen.totalsRow.at(-1))),
      ],
    ]);
    expect(orderBodyRows.find((row) => row[0] === PLAIN_SELLER_NAME)).toEqual([
      PLAIN_SELLER_NAME,
      'Buyer Three',
      '-',
      '1',
      '$12.34',
    ]);
  });
});
