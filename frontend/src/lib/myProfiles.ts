import type { ApolloClient } from '@apollo/client';
import { LIST_MY_PROFILES } from './graphql';
import type { GqlListMyProfilesQuery } from '../types/graphql-generated';

export type MyProfile = GqlListMyProfilesQuery['listMyProfiles']['profiles'][number];

function normalizePage(connection: GqlListMyProfilesQuery['listMyProfiles'] | undefined) {
  return { profiles: connection?.profiles ?? [], nextToken: connection?.nextToken ?? null };
}

async function queryProfilesPage(client: ApolloClient, nextToken: string | undefined) {
  const { data, error } = await client.query<GqlListMyProfilesQuery>({
    query: LIST_MY_PROFILES,
    variables: { nextToken },
    fetchPolicy: 'network-only',
  });
  if (error) {
    throw error;
  }
  return normalizePage(data?.listMyProfiles);
}

export async function fetchAllMyProfiles(client: ApolloClient): Promise<MyProfile[]> {
  const profiles: MyProfile[] = [];
  let nextToken: string | undefined;
  do {
    const page = await queryProfilesPage(client, nextToken);
    profiles.push(...page.profiles);
    nextToken = page.nextToken ?? undefined;
  } while (nextToken);
  return profiles;
}
