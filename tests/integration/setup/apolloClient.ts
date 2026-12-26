import { ApolloClient, InMemoryCache, HttpLink, ApolloLink } from '@apollo/client';
import { setContext } from '@apollo/client/link/context';
import { RetryLink } from '@apollo/client/link/retry';
import { signInUser, AuthResult } from './cognitoAuth';
import { getAwsConfig } from './awsConfig';

const transportRetryLink = new RetryLink({
  attempts: (count, _operation, error) => {
    const receivedResponse =
      typeof (error as { statusCode?: number }).statusCode === 'number';
    if (!receivedResponse && count < 3) {
      console.warn(
        `⚠️  AppSync transport error (attempt ${count}/3), retrying: ${error.message}`
      );
      return true;
    }
    return false;
  },
  delay: { initial: 500, max: 3000, jitter: true },
});

interface AuthConfig {
  accessToken: string;
}

export function createApiKeyClient(): ApolloClient<any> {
  const apiKey = process.env.TEST_APPSYNC_API_KEY;
  if (!apiKey) {
    throw new Error(
      'TEST_APPSYNC_API_KEY is not set; the stack has no API_KEY auth mode (see scripts/generate_integration_env.py)'
    );
  }

  const endpoint = process.env.TEST_APPSYNC_ENDPOINT!;
  const httpLink = new HttpLink({ uri: endpoint });
  const keyLink = setContext((_, { headers }) => ({
    headers: { ...headers, 'x-api-key': apiKey },
  }));

  return new ApolloClient({
    link: keyLink.concat(transportRetryLink).concat(httpLink),
    cache: new InMemoryCache(),
    defaultOptions: {
      query: { fetchPolicy: 'no-cache' },
      mutate: { fetchPolicy: 'no-cache' },
    },
  });
}

export function createUnauthenticatedClient(): ApolloClient<any> {
  const httpLink = new HttpLink({ uri: process.env.TEST_APPSYNC_ENDPOINT! });
  return new ApolloClient({
    link: transportRetryLink.concat(httpLink),
    cache: new InMemoryCache(),
    defaultOptions: {
      query: { fetchPolicy: 'no-cache' },
      mutate: { fetchPolicy: 'no-cache' },
    },
  });
}

export interface AuthenticatedClientResult {
  client: ApolloClient<any>;
  accountId: string;
  email: string;
}

export async function createAuthenticatedClient(
  userType: 'owner' | 'contributor' | 'readonly'
): Promise<AuthenticatedClientResult> {
  const config = await getAwsConfig();
  const endpoint = config.appSyncEndpoint;

  let email: string;
  let password: string;

  switch (userType) {
    case 'owner':
      email = process.env.TEST_OWNER_EMAIL!;
      password = process.env.TEST_OWNER_PASSWORD!;
      break;
    case 'contributor':
      email = process.env.TEST_CONTRIBUTOR_EMAIL!;
      password = process.env.TEST_CONTRIBUTOR_PASSWORD!;
      break;
    case 'readonly':
      email = process.env.TEST_READONLY_EMAIL!;
      password = process.env.TEST_READONLY_PASSWORD!;
      break;
  }

  if (!email || !password) {
    throw new Error(`Credentials not set for ${userType} user`);
  }

  const authResult = await signInUser(
    email,
    password,
    userType === 'owner' ? process.env.TEST_OWNER_TOTP_SECRET : undefined,
  );

  const httpLink = new HttpLink({
    uri: endpoint,
  });

  const authLink = setContext((_, { headers }) => {
    return {
      headers: {
        ...headers,
        Authorization: authResult.tokens.idToken,
      },
    };
  });

  const client = new ApolloClient({
    link: authLink.concat(transportRetryLink).concat(httpLink),
    cache: new InMemoryCache(),
    defaultOptions: {
      query: { fetchPolicy: 'no-cache' },
      mutate: { fetchPolicy: 'no-cache' },
    },
  });

  return {
    client,
    accountId: authResult.accountId,
    email: authResult.email,
  };
}

