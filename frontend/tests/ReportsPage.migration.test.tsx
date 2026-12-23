/**
 * `ReportsPage` on the shared browser engine (delivery checklist §8.2.4, WEB-MIG-02).
 *
 * The page's own contract, checked on the page rather than in the library beside it:
 *
 * - every Order page is read, so the table holds the campaign's orders and not the
 *   first page of them;
 * - a page that fails is said out loud, and nothing is offered for download over a
 *   partial load;
 * - an empty campaign still says so, and still offers no download;
 * - both downloads are named the way the shipped writers named them;
 * - the only read the page makes is `listOrdersByCampaign` — no campaign-report
 *   request, no pre-signed URL, no server-side report anywhere in the browser.
 */

import '@testing-library/jest-dom';
import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ApolloProvider } from '@apollo/client/react';
import { ReportsPage } from '../src/pages/ReportsPage';
import * as apiUtils from '../src/lib/api-utils';
import { reportsCampaignUrlId, reportsOrdersByPage } from './reportFixtures/legacyCampaignOrders';

/** One read the page made: the operation it named and the variables it sent. */
interface Asked {
  operation: string;
  variables: Record<string, unknown>;
}

/** The operation an Apollo query document names — the query itself, not a fragment. */
function operationOf(query: { definitions: readonly { operation?: string; name?: { value?: string } }[] }): string {
  const definition = query.definitions.find((entry) => entry.operation === 'query');
  return String(definition?.name?.value ?? '');
}

/** The authorized campaign answer the pre-publish access recheck reads. */
const campaignAccessAnswer = () => ({ data: { getCampaign: { campaignId: 'CAMPAIGN#reports-demo', profileId: 'PROFILE#reports-scout' } } });

/**
 * A client that answers `ListOrdersByCampaign` from the fixture's pages.
 *
 * Pages are keyed by the `nextToken` asked for, so a page that stops after the first
 * one shows up here as a cursor that was never asked for — not as a shorter table
 * that nobody notices.
 */
function pagingClient(asked: Asked[]): unknown {
  return {
    query: async (request: { query: Parameters<typeof operationOf>[0]; variables: Record<string, unknown> }) => {
      const name = operationOf(request.query);
      asked.push({ operation: name, variables: request.variables });
      if (name === 'GetCampaignAccess') return campaignAccessAnswer();
      return { data: { listOrdersByCampaign: fixturePageAt(request.variables.nextToken) } };
    },
  };
}

function fixturePageAt(nextToken: unknown): { orders: unknown[]; nextToken: string | null } {
  const pageNumber = nextToken ? Number.parseInt(String(nextToken).replace('token-', ''), 10) : 0;
  const next = pageNumber + 1 < reportsOrdersByPage.length ? `token-${pageNumber + 1}` : null;
  return { orders: reportsOrdersByPage[pageNumber] ?? [], nextToken: next };
}

/** A client whose first page answers and whose second page is refused. */
function failingClient(asked: Asked[]): unknown {
  return {
    query: async (request: { query: Parameters<typeof operationOf>[0]; variables: Record<string, unknown> }) => {
      const name = operationOf(request.query);
      asked.push({ operation: name, variables: request.variables });
      if (name === 'GetCampaignAccess') return campaignAccessAnswer();
      if (request.variables.nextToken === undefined) {
        return { data: { listOrdersByCampaign: { orders: reportsOrdersByPage[0], nextToken: 'token-0' } } };
      }
      return { error: Object.assign(new Error('FORBIDDEN: this campaign is not yours'), { extensions: { code: 'FORBIDDEN' } }) };
    },
  };
}

/** A client that answers a campaign holding no orders at all. */
function emptyClient(asked: Asked[]): unknown {
  return {
    query: async (request: { query: Parameters<typeof operationOf>[0]; variables: Record<string, unknown> }) => {
      const name = operationOf(request.query);
      asked.push({ operation: name, variables: request.variables });
      if (name === 'GetCampaignAccess') return campaignAccessAnswer();
      return { data: { listOrdersByCampaign: { orders: [], nextToken: null } } };
    },
  };
}

function renderPage(client: unknown): void {
  render(
    <ApolloProvider client={client as never}>
      <MemoryRouter initialEntries={[`/scouts/PROFILE%23reports-scout/campaigns/${reportsCampaignUrlId}/reports`]}>
        <Routes>
          <Route path="/scouts/:profileId/campaigns/:campaignId/reports" element={<ReportsPage />} />
        </Routes>
      </MemoryRouter>
    </ApolloProvider>,
  );
}

/** Records every file the page hands the browser, by its download name. */
function captureDownloads(): string[] {
  const names: string[] = [];
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    names.push(this.getAttribute('download') ?? this.download);
  });
  vi.stubGlobal('URL', { createObjectURL: vi.fn(() => 'blob:captured'), revokeObjectURL: vi.fn() });
  return names;
}

/** The table's header labels, left to right. */
async function headerLabels(): Promise<string[]> {
  const cells = await screen.findAllByRole('columnheader');
  return cells.map((cell) => cell.textContent ?? '');
}

describe('WEB-MIG-02: ReportsPage reads every order page and writes the same files with no requestCampaignReport', () => {
  it('shows both pages, with the campaign products as columns', async () => {
    const asked: Asked[] = [];
    renderPage(pagingClient(asked));

    expect(await screen.findByText('Nina Park')).toBeInTheDocument();
    expect(screen.getByText('@SUM(A:A)')).toBeInTheDocument();
    expect(await headerLabels()).toEqual(['Name', 'Phone', 'Address', 'Butter Corn', 'Café Caramel', 'Kettle Corn', 'Sampler Mix', 'Total']);
    // Page one, then the cursor page one handed out: the table is the campaign, not a page.
    expect(asked.filter((read) => read.operation === 'ListOrdersByCampaign').map((read) => read.variables.nextToken ?? null)).toEqual([null, 'token-1']);
    expect([...new Set(asked.map((read) => read.operation))]).toEqual(['ListOrdersByCampaign', 'GetCampaignAccess']);
  });

  it('prints a dash for an unsold product and a missing phone, and money as money', async () => {
    renderPage(pagingClient([]));
    const nameCell = await screen.findByText('Ivy West');
    const cells = Array.from(nameCell.parentElement?.children ?? []).map((cell) => cell.textContent ?? '');
    expect(cells).toEqual(['Ivy West', '(202) 555-0143', 'Springfield', '-', '-', '3', '-', '$36.00']);
  });

  it('says so when a page fails, and offers neither an empty state nor downloads over the failure', async () => {
    const asked: Asked[] = [];
    renderPage(failingClient(asked));
    expect(await screen.findByRole('alert')).toHaveTextContent('FORBIDDEN');
    expect(screen.queryByText('No orders found for this campaign.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'CSV' })).not.toBeInTheDocument();
  });

  it('says so when the campaign has no orders, and hides both downloads', async () => {
    const asked: Asked[] = [];
    renderPage(emptyClient(asked));
    expect(await screen.findByText('No orders found for this campaign.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'CSV' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'XLSX' })).not.toBeInTheDocument();
    expect(asked.map((read) => read.operation)).toEqual(['ListOrdersByCampaign', 'GetCampaignAccess']);
  });

  it('fails closed when a share is revoked mid-walk and the deployed resolver answers an empty terminal page', async () => {
    const asked: Asked[] = [];
    const revokedClient = {
      query: async (request: { query: Parameters<typeof operationOf>[0]; variables: Record<string, unknown> }) => {
        const name = operationOf(request.query);
        asked.push({ operation: name, variables: request.variables });
        if (name === 'GetCampaignAccess') return { data: { getCampaign: null } };
        if (request.variables.nextToken === undefined) {
          return { data: { listOrdersByCampaign: { orders: reportsOrdersByPage[0], nextToken: 'token-0' } } };
        }
        // The deployed order resolver answers an empty terminal page on denial.
        return { data: { listOrdersByCampaign: { orders: [], nextToken: null } } };
      },
    };
    renderPage(revokedClient);
    expect(await screen.findByRole('alert')).toHaveTextContent('changed while this report was loading');
    expect(screen.queryByText('Nina Park')).not.toBeInTheDocument();
    expect(screen.queryByText('No orders found for this campaign.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'CSV' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'XLSX' })).not.toBeInTheDocument();
  });

  it('refuses an oversize campaign on screen and on both downloads, with guidance and no cells mounted', async () => {
    const names = captureDownloads();
    const oversizedClient = {
      query: async (request: { query: Parameters<typeof operationOf>[0] }) => {
        const name = operationOf(request.query);
        if (name === 'GetCampaignAccess') return campaignAccessAnswer();
        const first = reportsOrdersByPage[0][0];
        const orders = Array.from({ length: 10_000 }, (_, index) => ({
          ...first,
          orderId: `ORDER#big-${String(index)}`,
        }));
        return { data: { listOrdersByCampaign: { orders, nextToken: null } } };
      },
    };
    renderPage(oversizedClient);

    const notice = await screen.findByTestId('campaign-orders-oversize');
    expect(notice).toHaveTextContent(/cells exceed the 50,000-cell limit/);
    expect(notice).toHaveTextContent(/Narrow the available filters or reduce the selected scope/);
    expect(screen.queryAllByRole('columnheader')).toHaveLength(0);
    expect(screen.queryByText('Nina Park')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'CSV' }));
    expect(await screen.findByText(/too large to export as CSV/)).toBeInTheDocument();
    expect(screen.queryByText(/Failed to download/)).not.toBeInTheDocument();
    expect(names).toHaveLength(0);

    await userEvent.click(screen.getByRole('button', { name: 'XLSX' }));
    expect(await screen.findByText(/too large to export as a spreadsheet/)).toBeInTheDocument();
    expect(screen.queryByText(/Failed to download Excel/)).not.toBeInTheDocument();
    expect(names).toHaveLength(0);
  });

  it('downloads both files, named as the shipped writers named them', async () => {
    const names = captureDownloads();
    const asked: Asked[] = [];
    renderPage(pagingClient(asked));
    await screen.findByText('Nina Park');
    const phoneSpy = vi.spyOn(apiUtils, 'formatPhoneNumber');
    await userEvent.click(screen.getByRole('button', { name: 'CSV' }));
    await userEvent.click(screen.getByRole('button', { name: 'XLSX' }));
    await waitFor(() => expect(names).toEqual([`campaign-${reportsCampaignUrlId}.csv`, `campaign-${reportsCampaignUrlId}.xlsx`]));
    // Reuses the memoized CampaignOrderTable instead of re-running campaignOrderTable on download clicks.
    expect(phoneSpy).not.toHaveBeenCalled();
    // The page asked for rows and nothing else: no campaign report, no report URL.
    expect([...new Set(asked.map((read) => read.operation))]).toEqual(['ListOrdersByCampaign', 'GetCampaignAccess']);
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
