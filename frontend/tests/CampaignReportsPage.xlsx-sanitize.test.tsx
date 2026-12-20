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

const scopedCampaign = (profileId: string, id: string) => ({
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
}

/** A real ApolloClient over an ApolloLink that answers from the fixture records. */
function browserClient(options: FixtureOptions = {}, asked: string[] = []): ApolloClient {
  const answers: Record<string, () => Record<string, unknown>> = {
    ListMySharedCampaigns: () => ({ listMySharedCampaigns: options.sharedCampaigns ?? [TEST_CAMPAIGN] }),
    ListMyProfiles: () => ({ listMyProfiles: { profiles: options.profiles ?? PROFILES, nextToken: null } }),
    ListMyShares: () => ({ listMyShares: [] }),
    ListCampaignsByProfile: () => ({
      listCampaignsByProfile: { campaigns: options.campaigns?.[String(operationVariables.profileId)] ?? [], nextToken: null },
    }),
    ListOrdersByCampaign: () => ({
      listOrdersByCampaign: { orders: options.ordersByCampaign?.[String(operationVariables.campaignId)] ?? [], nextToken: null },
    }),
    GetCampaignAccess: () => ({
      getCampaign:
        Object.values(options.campaigns ?? {})
          .flat()
          .find((campaign) => campaign.campaignId === operationVariables.campaignId) ?? null,
    }),
  };
  let operationVariables: Record<string, unknown> = {};
  const link = new ApolloLink((operation) => {
    const name = String(operation.operationName);
    asked.push(name);
    operationVariables = operation.variables;
    if (name === 'ListOrdersByCampaign' && options.failOrders) {
      return new Observable((observer) => {
        observer.error(Object.assign(new Error('Backend failed to generate report'), { extensions: { code: 'INTERNAL_SERVER_ERROR' } }));
      });
    }
    const answer = answers[name] ?? (() => ({}));
    return new Observable((observer) => {
      observer.next({ data: answer() });
      observer.complete();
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

  test('hides the previous campaign report while a newly selected campaign is still loading', async () => {
    const user = userEvent.setup();
    const client = browserClient({
      sharedCampaigns: [TEST_CAMPAIGN, SECOND_CAMPAIGN],
      campaigns: { 'PROFILE#profile-a': [scopedCampaign('PROFILE#profile-a', 'CAMPAIGN#a-fall')], 'PROFILE#profile-b': [scopedCampaign('PROFILE#profile-b', 'CAMPAIGN#b-fall')] },
      ordersByCampaign: defaultOrders,
    });
    renderPage(client);

    await screen.findByText('Select Shared Campaign');
    await user.click(await screen.findByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Troop 101 - Fall Fundraiser 2025/i }));
    await generate(user);
    expect(screen.getByText('$120.00 Total Sales')).toBeInTheDocument();

    await user.click(screen.getByRole('combobox'));
    await user.click(await screen.findByRole('option', { name: /Pack 202 - Spring Fundraiser 2025/i }));
    // Pack 202 has no campaigns in the fixture, so the old unit's totals and
    // export buttons must disappear immediately rather than sit under Pack 202.
    expect(screen.queryByText('$120.00 Total Sales')).not.toBeInTheDocument();
    expect(await screen.findByText(/No sales data found for this unit in 2025/i)).toBeInTheDocument();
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
});
