import {
  CognitoIdentityProviderClient,
  ListUserPoolClientsCommand,
  ListUserPoolsCommand,
} from '@aws-sdk/client-cognito-identity-provider';

export interface AwsConfig {
  userPoolId: string;
  userPoolClientId: string;
  region: string;
}

let cachedConfig: AwsConfig | null = null;

export async function getAwsConfig(): Promise<AwsConfig> {
  if (cachedConfig) {
    return cachedConfig;
  }

  const region = process.env.TEST_REGION || 'us-east-1';
  let userPoolId: string;
  let userPoolClientId: string;

  if (process.env.TEST_USER_POOL_CLIENT_ID) {
    userPoolClientId = process.env.TEST_USER_POOL_CLIENT_ID;
    userPoolId = process.env.TEST_USER_POOL_ID || '';
    if (!userPoolId) {
      throw new Error('TEST_USER_POOL_CLIENT_ID is set but TEST_USER_POOL_ID is not');
    }
  } else {
    const client = new CognitoIdentityProviderClient({ region });
    const poolsResponse = await client.send(new ListUserPoolsCommand({ MaxResults: 20 }));
    const pool = poolsResponse.UserPools?.find((p) => p.Name?.toLowerCase().includes('kernelworx'));
    if (!pool?.Id) {
      throw new Error('Could not find a kernelworx Cognito user pool');
    }
    const clientsResponse = await client.send(
      new ListUserPoolClientsCommand({ UserPoolId: pool.Id, MaxResults: 60 })
    );
    const poolClient =
      clientsResponse.UserPoolClients?.find((c) => c.ClientName === 'KernelWorx-Web') ??
      clientsResponse.UserPoolClients?.[0];
    if (!poolClient?.ClientId) {
      throw new Error(`No clients found for user pool ${pool.Id}`);
    }
    userPoolId = pool.Id;
    userPoolClientId = poolClient.ClientId;
  }

  cachedConfig = { userPoolId, userPoolClientId, region };
  return cachedConfig;
}

export function resetAwsConfigCache(): void {
  cachedConfig = null;
}
