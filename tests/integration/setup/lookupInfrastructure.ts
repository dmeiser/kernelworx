
import {
  AppSyncClient,
  ListGraphqlApisCommand,
} from '@aws-sdk/client-appsync';
import {
  CognitoIdentityProviderClient,
  ListUserPoolsCommand,
  ListUserPoolClientsCommand,
} from '@aws-sdk/client-cognito-identity-provider';

function parseEnvironmentFromUrl(baseUrl: string): string {
  try {
    const url = new URL(baseUrl);
    const hostname = url.hostname.toLowerCase();

    if (hostname === 'localhost' || hostname.endsWith('.localhost')) {
      return 'dev';
    }

    if (hostname === 'kernelworx.app' || hostname === 'www.kernelworx.app') {
      return 'prod';
    }

    const parts = url.hostname.split('.');
    if (parts.length >= 3) {
      return parts[0];
    }
  } catch {
  }
  return 'dev';
}

function regionToAbbrev(region: string): string {
  return region
    .split('-')
    .filter((part) => part)
    .map((part) => part[0])
    .join('');
}

export async function resolveAppSyncEndpoint(): Promise<string | null> {
  if (process.env.TEST_APPSYNC_ENDPOINT) {
    return process.env.TEST_APPSYNC_ENDPOINT;
  }

  const baseUrl = process.env.E2E_BASE_URL || 'https://dev.kernelworx.app';
  const environment = parseEnvironmentFromUrl(baseUrl);
  const region = process.env.TEST_REGION || 'us-east-1';
  const regionAbbrev = regionToAbbrev(region);
  const expectedName = `kernelworx-api-${regionAbbrev}-${environment}`;

  try {
    const client = new AppSyncClient({ region });
    const command = new ListGraphqlApisCommand({ maxResults: 25 });
    const response = await client.send(command);

    const matchingApi = response.graphqlApis?.find((api) => api.name === expectedName);
    if (matchingApi?.uris?.GRAPHQL) {
      return matchingApi.uris.GRAPHQL;
    }
  } catch (error) {
    console.error(`Could not query AWS AppSync APIs: ${error}`);
  }

  return null;
}

export async function resolveUserPoolClientId(): Promise<string | null> {
  if (process.env.TEST_USER_POOL_CLIENT_ID) {
    return process.env.TEST_USER_POOL_CLIENT_ID;
  }

  const userPoolId = await resolveUserPoolId();
  if (!userPoolId) {
    return null;
  }

  try {
    const region = process.env.TEST_REGION || 'us-east-1';
    const client = new CognitoIdentityProviderClient({ region });
    const command = new ListUserPoolClientsCommand({
      UserPoolId: userPoolId,
      MaxResults: 60,
    });
    const response = await client.send(command);

    const appClient = response.UserPoolClients?.[0];
    if (appClient?.ClientId) {
      return appClient.ClientId;
    }
  } catch (error) {
    console.error(`Could not query Cognito User Pool clients: ${error}`);
  }

  return null;
}

export async function resolveUserPoolId(): Promise<string | null> {
  if (process.env.TEST_USER_POOL_ID) {
    return process.env.TEST_USER_POOL_ID;
  }

  const baseUrl = process.env.E2E_BASE_URL || 'https://dev.kernelworx.app';
  const environment = parseEnvironmentFromUrl(baseUrl);
  const region = process.env.TEST_REGION || 'us-east-1';
  const regionAbbrev = regionToAbbrev(region);
  const expectedName = `kernelworx-users-${regionAbbrev}-${environment}`;

  try {
    const client = new CognitoIdentityProviderClient({ region });
    const command = new ListUserPoolsCommand({ MaxResults: 60 });
    const response = await client.send(command);

    const matchingPool = response.UserPools?.find((pool) => pool.Name === expectedName);
    if (matchingPool?.Id) {
      return matchingPool.Id;
    }
  } catch (error) {
    console.error(`Could not query Cognito User Pools: ${error}`);
  }

  return null;
}
