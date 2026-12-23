import type { ApolloClient } from '@apollo/client';
import type { DocumentNode } from 'graphql';
import { abortContext, type ReportConnection, type ReportPageFetcher } from './reportLoader';

export interface TokenConnectionAnswer {
  rows: unknown[];
  nextToken: string | null;
}

export interface TokenConnectionRead {
  client: ApolloClient;
  query: DocumentNode;
  rootField: string;
  rowsField: string;
  variables?: Record<string, unknown>;
  signal?: AbortSignal;
}

export function tokenAnswerOf(
  data: Record<string, unknown> | undefined,
  read: Pick<TokenConnectionRead, 'rootField' | 'rowsField'>,
): TokenConnectionAnswer {
  const connection = data?.[read.rootField] as Record<string, unknown> | undefined;
  return { rows: rowsOf(connection, read), nextToken: tokenOf(connection as Record<string, unknown>, read.rootField) };
}

function rowsOf(
  connection: Record<string, unknown> | undefined,
  read: Pick<TokenConnectionRead, 'rootField' | 'rowsField'>,
): unknown[] {
  const rows = connection?.[read.rowsField];
  if (!Array.isArray(rows)) {
    throw new Error(`The ${read.rootField} read answered no ${read.rowsField} list.`);
  }
  return rows;
}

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

function toConnection(answer: TokenConnectionAnswer): ReportConnection<unknown> {
  return {
    items: answer.rows,
    pageInfo: { endCursor: answer.nextToken, hasNextPage: answer.nextToken !== null },
  };
}

async function ask(read: TokenConnectionRead, cursor: string | null, limit: number): Promise<TokenConnectionAnswer> {
  const { data, error } = await read.client.query<Record<string, unknown>>({
    query: read.query,
    variables: { ...(read.variables ?? {}), limit, ...(cursor === null ? {} : { nextToken: cursor }) },
    fetchPolicy: 'no-cache',
    context: abortContext(read.signal),
  });
  if (error) throw error;
  return tokenAnswerOf(data, read);
}

export function tokenConnectionFetcher<T>(read: TokenConnectionRead): ReportPageFetcher<T> {
  return async (cursor, limit) => {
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
