/**
 * The legacy connections, in the shape the shared reporting loader walks
 * (delivery checklist §8.1.2, BROWSER_REPORTING_ARCHITECTURE §5).
 *
 * The Show & Sell connections answer `{ items, pageInfo }`; the legacy
 * `listMyProfiles`, `listCampaignsByProfile`, and `listOrdersByCampaign`
 * connections answer `{ <rowsField>, nextToken }`. One adapter stands between
 * them so the legacy reports are walked by the same loader as every other report
 * — same page cap, same cursor discipline, same refusal of a dataset that stopped
 * short — instead of growing a second pagination implementation that none of the
 * §7.1.1 loader tests cover.
 *
 * Two differences are the adapter's to absorb, and both are stated here rather
 * than left to chance:
 *
 * - A legacy token says only "ask again from here", so the page that carries one
 *   is a page with more rows behind it and the page that carries none is the end.
 *   `hasNextPage` is derived from the token, never assumed.
 * - A DynamoDB query can answer an empty page that still carries a token, because
 *   every row on it was rejected by a filter. That is neither an incomplete read
 *   nor the end, so the adapter keeps asking until a page arrives with rows or the
 *   token runs out. It never hands the walker an empty page that promises more,
 *   which is the shape the walker refuses on purpose.
 * - An empty page that carries *no* token ends the walk, and that is true of a
 *   continuation page too. A DynamoDB `Query` with a `Limit` hands back a
 *   `LastEvaluatedKey` whenever it stopped at the limit, without knowing the
 *   partition is finished, so a dataset whose row count is an exact multiple of the
 *   page size always ends with one page with no token: two rows fetched two at a
 *   time are page one (2 rows, token) and page two (`[]`, no token), and that is a
 *   complete dataset. Treating such a page as a fault would fail the report of any
 *   unit whose counts land on a page boundary.
 * - Because of that, a page boundary cannot tell a complete dataset from a revoked
 *   read. `query_campaigns_fn.js:47-50` and `query_orders_by_campaign_fn.js:6-18`
 *   answer `{ items: [], nextToken: null }` when the access check fails, which is
 *   byte for byte the trailing page above. The access question is therefore answered
 *   where it can be answered — at the load boundary, which re-reads who the caller
 *   may still see before publishing rows
 *   (`loadLegacyCampaigns` / `loadLegacyOrders`, `revalidateAccess`).
 * - The selected `nextToken` field has to be *there*. A page that answers rows and
 *   omits the field is an incomplete answer, and reading an absent field as `null`
 *   would end the walk on a prefix exactly as a revocation would.
 */

import type { ApolloClient } from '@apollo/client';
import type { DocumentNode } from 'graphql';
import { abortContext, type ReportConnection, type ReportPageFetcher } from './reportLoader';

/** One legacy connection answer: its rows, and the token for whatever follows. */
export interface LegacyConnectionAnswer {
  rows: unknown[];
  nextToken: string | null;
}

/** What one legacy connection read is: a client, a document, and the two field names. */
export interface LegacyConnectionRead {
  client: ApolloClient;
  query: DocumentNode;
  /** The root field the operation answers (`listMyProfiles`). */
  rootField: string;
  /** The field inside that connection holding the rows (`profiles`). */
  rowsField: string;
  /** Variables besides `limit` and `nextToken`, which the walker owns. */
  variables?: Record<string, unknown>;
  signal?: AbortSignal;
}

/**
 * One legacy answer, read out of the Apollo response.
 *
 * A connection that answers no row list is refused here rather than translated
 * into an empty page: an empty first page would end the walk and the report would
 * be published from nothing.
 */
export function legacyAnswerOf(
  data: Record<string, unknown> | undefined,
  read: Pick<LegacyConnectionRead, 'rootField' | 'rowsField'>,
): LegacyConnectionAnswer {
  const connection = data?.[read.rootField] as Record<string, unknown> | undefined;
  return { rows: rowsOf(connection, read), nextToken: tokenOf(connection as Record<string, unknown>, read.rootField) };
}

/** The connection's rows, or the failure that says the read answered no list at all. */
function rowsOf(
  connection: Record<string, unknown> | undefined,
  read: Pick<LegacyConnectionRead, 'rootField' | 'rowsField'>,
): unknown[] {
  const rows = connection?.[read.rowsField];
  if (!Array.isArray(rows)) {
    throw new Error(`The ${read.rootField} read answered no ${read.rowsField} list.`);
  }
  return rows;
}

/**
 * The token for whatever follows this page, or null when the walk is over.
 *
 * Every legacy document selects `nextToken`, so a connection that answers rows
 * without the field has answered part of a page. Treating that as the end would
 * publish a prefix as a complete report, which is the same failure an unauthorized
 * empty page causes.
 */
function tokenOf(connection: Record<string, unknown>, rootField: string): string | null {
  if (!('nextToken' in connection)) {
    throw new Error(`The ${rootField} read answered a page with no nextToken field.`);
  }
  const token = connection.nextToken;
  if (token === null) return null;
  if (typeof token !== 'string') {
    throw new Error(`The ${rootField} read answered nextToken as ${typeof token}.`);
  }
  return token;
}

/** The walker's page for one legacy answer: a token means more rows, no token is the end. */
function toConnection(answer: LegacyConnectionAnswer): ReportConnection<unknown> {
  return {
    items: answer.rows,
    pageInfo: { endCursor: answer.nextToken, hasNextPage: answer.nextToken !== null },
  };
}

/** Ask for one legacy page, carrying the walker's cursor as the document's `nextToken`. */
async function ask(read: LegacyConnectionRead, cursor: string | null, limit: number): Promise<LegacyConnectionAnswer> {
  const { data, error } = await read.client.query<Record<string, unknown>>({
    query: read.query,
    variables: { ...(read.variables ?? {}), limit, ...(cursor === null ? {} : { nextToken: cursor }) },
    fetchPolicy: 'no-cache',
    context: abortContext(read.signal),
  });
  if (error) throw error;
  return legacyAnswerOf(data, read);
}

/**
 * The page fetcher for one legacy connection, empty continuation pages absorbed.
 *
 * The loop that steps past an empty page remembers every token it asked for: a
 * read that answered the same token twice would otherwise spin here forever, so
 * it is named as the fault it is instead of never reaching the walker that would
 * have refused a stalled cursor.
 */
export function legacyConnectionFetcher<T>(read: LegacyConnectionRead): ReportPageFetcher<T> {
  return async (cursor, limit) => {
    // Per page request, not per fetcher: the loader retries a cursor after a
    // transient failure, and a retry that re-asks an empty page's token is the
    // same read, not a loop. The walker owns the cross-request cursor discipline.
    // Seeded with the cursor this request was asked with: a connection that
    // stalls by answering with the token it was just given is caught on the
    // first repeat, instead of costing one round trip per retry.
    const skipped = new Set<string>(cursor === null ? [] : [cursor]);
    let answer = await ask(read, cursor, limit);
    while (answer.rows.length === 0 && answer.nextToken !== null) {
      if (skipped.has(answer.nextToken)) {
        throw new Error(`The ${read.rootField} read answered token ${answer.nextToken} twice.`);
      }
      skipped.add(answer.nextToken);
      answer = await ask(read, answer.nextToken, limit);
    }
    return toConnection(answer) as ReportConnection<T>;
  };
}
