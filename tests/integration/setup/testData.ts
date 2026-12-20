import { ApolloClient, gql } from '@apollo/client';
import { DynamoDBClient, DeleteItemCommand, QueryCommand } from '@aws-sdk/client-dynamodb';

const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });

export const TABLE_NAMES = {
  profiles: process.env.PROFILES_TABLE_NAME || 'kernelworx-profiles-ue1-dev',
  shares: process.env.SHARES_TABLE_NAME || 'kernelworx-shares-ue1-dev',
  invites: process.env.INVITES_TABLE_NAME || 'kernelworx-invites-ue1-dev',
  campaigns: process.env.CAMPAIGNS_TABLE_NAME || 'kernelworx-campaigns-ue1-dev',
  orders: process.env.ORDERS_TABLE_NAME || 'kernelworx-orders-ue1-dev',
  catalogs: process.env.CATALOGS_TABLE_NAME || 'kernelworx-catalogs-ue1-dev',
  accounts: process.env.ACCOUNTS_TABLE_NAME || 'kernelworx-accounts-ue1-dev',
  sharedCampaigns: process.env.SHARED_CAMPAIGNS_TABLE_NAME || 'kernelworx-shared-campaigns-ue1-dev',
};

interface TestResource {
  profileId?: string;
  ownerAccountId?: string;
  campaignId?: string;
  orderId?: string;
  shareAccountId?: string;
  catalogIds?: string[];
}

export async function cleanupTestData(resources: TestResource): Promise<void> {
  const { profileId, ownerAccountId, campaignId, orderId, shareAccountId, catalogIds } = resources;

  try {
    if (orderId) {
      await deleteOrderById(orderId);
    }

    if (campaignId) {
      await deleteCampaignById(campaignId);
    }

    if (profileId && shareAccountId) {
      await deleteShare(profileId, shareAccountId);
    }

    if (profileId) {
      await deleteInvitesByProfile(profileId);
    }

    if (catalogIds && catalogIds.length > 0) {
      for (const catalogId of catalogIds) {
        await deleteFromTable(TABLE_NAMES.catalogs, 'catalogId', catalogId);
      }
    }

    if (profileId && ownerAccountId) {
      await deleteProfile(ownerAccountId, profileId);
    }
  } catch (error) {
    console.error('Cleanup error:', error);
  }
}

async function deleteShare(profileId: string, targetAccountId: string): Promise<void> {
  const normalizedAccountId = targetAccountId.startsWith('ACCOUNT#') 
    ? targetAccountId 
    : `ACCOUNT#${targetAccountId}`;
  
  const command = new DeleteItemCommand({
    TableName: TABLE_NAMES.shares,
    Key: {
      profileId: { S: profileId },
      targetAccountId: { S: normalizedAccountId },
    },
  });

  await dynamoClient.send(command);
}

async function deleteInvitesByProfile(profileId: string): Promise<void> {
  const queryCommand = new QueryCommand({
    TableName: TABLE_NAMES.invites,
    IndexName: 'profileId-index',
    KeyConditionExpression: 'profileId = :pid',
    ExpressionAttributeValues: {
      ':pid': { S: profileId },
    },
  });

  const result = await dynamoClient.send(queryCommand);
  
  if (result.Items) {
    for (const item of result.Items) {
      const inviteCode = item.inviteCode.S!;
      const deleteCommand = new DeleteItemCommand({
        TableName: TABLE_NAMES.invites,
        Key: {
          inviteCode: { S: inviteCode },
        },
      });
      await dynamoClient.send(deleteCommand);
    }
  }
}

async function deleteProfile(ownerAccountId: string, profileId: string): Promise<void> {
  const command = new DeleteItemCommand({
    TableName: TABLE_NAMES.profiles,
    Key: {
      ownerAccountId: { S: ownerAccountId },
      profileId: { S: profileId },
    },
  });

  await dynamoClient.send(command);
}

async function deleteFromTable(tableName: string, keyName: string, keyValue: string): Promise<void> {
  const command = new DeleteItemCommand({
    TableName: tableName,
    Key: {
      [keyName]: { S: keyValue },
    },
  });

  await dynamoClient.send(command);
}

async function deleteOrderById(orderId: string): Promise<void> {
  const queryCommand = new QueryCommand({
    TableName: TABLE_NAMES.orders,
    IndexName: 'orderId-index',
    KeyConditionExpression: 'orderId = :oid',
    ExpressionAttributeValues: {
      ':oid': { S: orderId },
    },
  });

  const result = await dynamoClient.send(queryCommand);
  
  if (result.Items && result.Items.length > 0) {
    const campaignId = result.Items[0].campaignId.S!;
    const deleteCommand = new DeleteItemCommand({
      TableName: TABLE_NAMES.orders,
      Key: {
        campaignId: { S: campaignId },
        orderId: { S: orderId },
      },
    });
    await dynamoClient.send(deleteCommand);
  }
}

async function deleteCampaignById(campaignId: string): Promise<void> {
  const queryCommand = new QueryCommand({
    TableName: TABLE_NAMES.campaigns,
    IndexName: 'campaignId-index',
    KeyConditionExpression: 'campaignId = :sid',
    ExpressionAttributeValues: {
      ':sid': { S: campaignId },
    },
  });

  const result = await dynamoClient.send(queryCommand);
  
  if (result.Items && result.Items.length > 0) {
    const profileId = result.Items[0].profileId.S!;
    const deleteCommand = new DeleteItemCommand({
      TableName: TABLE_NAMES.campaigns,
      Key: {
        profileId: { S: profileId },
        campaignId: { S: campaignId },
      },
    });
    await dynamoClient.send(deleteCommand);
  }
}

export async function deleteTestAccounts(accountIds: string[]): Promise<void> {
  for (const accountId of accountIds) {
    const pk = accountId.startsWith('ACCOUNT#') ? accountId : `ACCOUNT#${accountId}`;
    try {
      const command = new DeleteItemCommand({
        TableName: TABLE_NAMES.accounts,
        Key: {
          accountId: { S: pk },
        },
      });
      await dynamoClient.send(command);
      console.log(`Deleted account: ${pk}`);
    } catch (error) {
      console.warn(`Failed to delete account ${pk}:`, error);
    }
  }
}

export const DELETE_PROFILE = gql`
  mutation DeleteProfile($profileId: ID!) {
    deleteProfile(profileId: $profileId) {
      profileId
    }
  }
`;

export async function deleteTestProfile(
  client: ApolloClient,
  profileId: string
): Promise<void> {
  try {
    await client.mutate({
      mutation: DELETE_PROFILE,
      variables: { profileId },
    });
  } catch (error) {
    console.warn(`Failed to delete profile ${profileId}:`, error);
  }
}

const DELETE_CATALOG = gql`
  mutation DeleteCatalog($catalogId: ID!) {
    deleteCatalog(catalogId: $catalogId)
  }
`;

/**
 * Delete a catalog via GraphQL, retrying when the catalog is still in use.
 * Workaround for GSI eventual consistency: the catalogId-index may still
 * report campaigns as using the catalog immediately after they were deleted.
 */
export async function deleteCatalogWithRetry(
  client: ApolloClient<any>,
  catalogId: string,
  maxAttempts: number = 15,
  delayMs: number = 1000
): Promise<void> {
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      await client.mutate({
        mutation: DELETE_CATALOG,
        variables: { catalogId },
      });
      return;
    } catch (error: any) {
      const message = error?.message ?? String(error);
      const isLastAttempt = attempt === maxAttempts;
      const isCatalogInUse = /Cannot delete catalog/i.test(message);
      if (!isCatalogInUse || isLastAttempt) {
        throw error;
      }
      console.log(`⏳ Catalog ${catalogId} still in use, retrying delete (${attempt}/${maxAttempts})...`);
      await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
  }
}

const GET_CAMPAIGN = gql`
  query GetCampaign($campaignId: ID!) {
    getCampaign(campaignId: $campaignId) {
      campaignId
    }
  }
`;

const DELETE_CAMPAIGN = gql`
  mutation DeleteCampaign($campaignId: ID!) {
    deleteCampaign(campaignId: $campaignId)
  }
`;

export async function deleteCampaign(
  client: ApolloClient<any>,
  campaignId: string
): Promise<void> {
  await waitForGSIConsistency(
    async () => {
      const res = await client.query({
        query: GET_CAMPAIGN,
        variables: { campaignId },
        fetchPolicy: 'network-only',
      });
      return res.data?.getCampaign ? [res.data.getCampaign] : [];
    },
    (items) => items.length > 0,
    10,
    1000
  );
  await client.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
}

export function getTestPrefix(): string {
  return `TEST-${Date.now()}`;
}

export async function waitForGSIConsistency<T>(
  queryFn: () => Promise<T[]>,
  checkFn: (items: T[]) => boolean,
  maxAttempts: number = 30,
  delayMs: number = 1000
): Promise<T[]> {
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    const items = await queryFn();
    if (checkFn(items)) {
      console.log(`✅ GSI consistency achieved after ${attempt} attempts (${attempt * delayMs}ms)`);
      return items;
    }
    
    if (attempt < maxAttempts) {
      console.log(`⏳ GSI not consistent yet, attempt ${attempt}/${maxAttempts}, waiting ${delayMs}ms...`);
      await new Promise(resolve => setTimeout(resolve, delayMs));
    }
  }
  
  throw new Error(`GSI consistency timeout after ${maxAttempts} attempts (${maxAttempts * delayMs}ms)`);
}
