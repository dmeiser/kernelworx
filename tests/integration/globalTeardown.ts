
import { DynamoDBClient, ScanCommand, DeleteItemCommand, QueryCommand, GetItemCommand } from '@aws-sdk/client-dynamodb';
import { AdminDeleteUserCommand, CognitoIdentityProviderClient, ListUsersCommand } from '@aws-sdk/client-cognito-identity-provider';
import dotenv from 'dotenv';
import path from 'path';
import { fileURLToPath } from 'url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
dotenv.config({ path: path.resolve(__dirname, '../../.env') });

const dynamodbRegion = process.env.TEST_REGION || 'us-east-1';
const dynamodb = new DynamoDBClient({ region: dynamodbRegion });
const cognito = new CognitoIdentityProviderClient({ region: process.env.TEST_REGION || 'us-east-1' });

function parseEnvironmentFromUrl(baseUrl: string): string {
  try {
    const url = new URL(baseUrl);
    const hostname = url.hostname.toLowerCase();
    if (hostname === 'localhost' || hostname.endsWith('.localhost')) return 'dev';
    if (hostname === 'kernelworx.app' || hostname === 'www.kernelworx.app') return 'prod';
    const parts = url.hostname.split('.');
    if (parts.length >= 3) return parts[0];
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

function resolveTableName(baseName: string): string {
  const envKey = `${baseName.toUpperCase()}_TABLE_NAME`;
  if (process.env[envKey]) return process.env[envKey] as string;
  const baseUrl = process.env.E2E_BASE_URL || 'https://dev.kernelworx.app';
  const environment = parseEnvironmentFromUrl(baseUrl);
  const region = process.env.TEST_REGION || 'us-east-1';
  const regionAbbrev = regionToAbbrev(region);
  const slug = baseName.toLowerCase().replace(/_/g, '-');
  return `kernelworx-${slug}-${regionAbbrev}-${environment}`;
}

const SHARED_CAMPAIGNS_TABLE = resolveTableName('SHARED_CAMPAIGNS');
const PROFILES_TABLE = resolveTableName('PROFILES');
const CAMPAIGNS_TABLE = resolveTableName('CAMPAIGNS');
const ORDERS_TABLE = resolveTableName('ORDERS');
const CATALOGS_TABLE = resolveTableName('CATALOGS');
const SHARES_TABLE = resolveTableName('SHARES');
const INVITES_TABLE = resolveTableName('INVITES');
const ACCOUNTS_TABLE = resolveTableName('ACCOUNTS');
const TEST_USER_POOL_ID = process.env.TEST_USER_POOL_ID;

async function cleanupUnconfirmedSmokeUsers(): Promise<number> {
  if (!TEST_USER_POOL_ID) {
    console.log('  TEST_USER_POOL_ID not configured, skipping Cognito smoke user cleanup');
    return 0;
  }

  console.log('  Cleaning up smoke+ Cognito users (UNCONFIRMED and CONFIRMED)...');
  let deleted = 0;
  let paginationToken: string | undefined;

  try {
    do {
      const result = await cognito.send(
        new ListUsersCommand({
          UserPoolId: TEST_USER_POOL_ID,
          Filter: 'email ^= "smoke+"',
          PaginationToken: paginationToken,
          Limit: 60,
        })
      );

      for (const user of result.Users || []) {
        if (!user.Username) {
          continue;
        }

        try {
          await cognito.send(
            new AdminDeleteUserCommand({
              UserPoolId: TEST_USER_POOL_ID,
              Username: user.Username,
            })
          );
          deleted++;
        } catch (error) {
          console.error(`    Failed to delete smoke user ${user.Username}:`, error);
        }
      }

      paginationToken = result.PaginationToken;
    } while (paginationToken);
  } catch (error) {
    console.error('  Failed to list/delete smoke users:', error);
  }

  return deleted;
}

const TEST_USER_EMAILS = [
  process.env.TEST_OWNER_EMAIL,
  process.env.TEST_CONTRIBUTOR_EMAIL,
  process.env.TEST_READONLY_EMAIL,
  process.env.TEST_SMOKE_EMAIL,
].filter(Boolean) as string[];

let TEST_ACCOUNT_IDS: string[] = [];

async function getTestAccountIds(): Promise<string[]> {
  if (TEST_ACCOUNT_IDS.length > 0) {
    return TEST_ACCOUNT_IDS;
  }

  for (const email of TEST_USER_EMAILS) {
    try {
      const result = await dynamodb.send(new QueryCommand({
        TableName: ACCOUNTS_TABLE,
        IndexName: 'email-index',
        KeyConditionExpression: 'email = :email',
        ExpressionAttributeValues: {
          ':email': { S: email },
        },
        ProjectionExpression: 'accountId',
      }));

      const accountId = result.Items?.[0]?.accountId?.S;
      if (accountId) {
        TEST_ACCOUNT_IDS.push(accountId);
      }
    } catch (error) {
      console.error(`  Failed to lookup account for ${email}:`, error);
    }
  }

  return TEST_ACCOUNT_IDS;
}

async function cleanupSharedCampaigns(): Promise<number> {
  console.log('  Scanning campaign shared campaigns table...');

  const testAccountIds = await getTestAccountIds();
  const normalizedTestIds = new Set(
    testAccountIds.flatMap((id) => [id, id.replace(/^ACCOUNT#/, '')]),
  );

  const scanResult = await dynamodb.send(new ScanCommand({
    TableName: SHARED_CAMPAIGNS_TABLE,
    ProjectionExpression: 'sharedCampaignCode, createdBy',
  }));

  const items = scanResult.Items || [];
  let deleted = 0;

  for (const item of items) {
    const sharedCampaignCode = item.sharedCampaignCode?.S;
    const createdBy = item.createdBy?.S;
    const normalizedCreatedBy = createdBy?.replace(/^ACCOUNT#/, '') || '';

    if (sharedCampaignCode && normalizedTestIds.has(normalizedCreatedBy)) {
      try {
        await dynamodb.send(new DeleteItemCommand({
          TableName: SHARED_CAMPAIGNS_TABLE,
          Key: {
            sharedCampaignCode: { S: sharedCampaignCode },
          },
        }));
        deleted++;
      } catch (error) {
        console.error(`  Failed to delete shared campaign ${sharedCampaignCode}:`, error);
      }
    }
  }

  return deleted;
}

async function cleanupTestProfiles(): Promise<number> {
  console.log('  Querying profiles table by test user ownership...');
  
  const testAccountIds = await getTestAccountIds();
  let deleted = 0;
  
  for (const accountId of testAccountIds) {
    try {
      const queryResult = await dynamodb.send(new QueryCommand({
        TableName: PROFILES_TABLE,
        KeyConditionExpression: 'ownerAccountId = :ownerAccountId',
        ExpressionAttributeValues: {
          ':ownerAccountId': { S: accountId },
        },
        ProjectionExpression: 'ownerAccountId, profileId, sellerName',
      }));
      
      const items = queryResult.Items || [];
      console.log(`    Found ${items.length} profile(s) for account ${accountId}`);
      
      for (const item of items) {
        const ownerAccountId = item.ownerAccountId?.S;
        const profileId = item.profileId?.S;
        const sellerName = item.sellerName?.S;
        
        if (ownerAccountId && profileId) {
          try {
            await dynamodb.send(new DeleteItemCommand({
              TableName: PROFILES_TABLE,
              Key: {
                ownerAccountId: { S: ownerAccountId },
                profileId: { S: profileId },
              },
            }));
            deleted++;
          } catch (error) {
            console.error(`    Failed to delete profile ${sellerName} (${profileId}):`, error);
          }
        }
      }
    } catch (error) {
      console.error(`  Failed to query profiles for account ${accountId}:`, error);
    }
  }
  
  return deleted;
}

async function cleanupTestCatalogs(): Promise<number> {
  console.log('  Querying catalogs table by test user ownership...');
  
  const testAccountIds = await getTestAccountIds();
  let deleted = 0;
  
  for (const accountId of testAccountIds) {
    try {
      console.log(`    Querying catalogs for account: ${accountId}`);
      const queryResult = await dynamodb.send(new QueryCommand({
        TableName: CATALOGS_TABLE,
        IndexName: 'ownerAccountId-index',
        KeyConditionExpression: 'ownerAccountId = :ownerAccountId',
        ExpressionAttributeValues: {
          ':ownerAccountId': { S: accountId },
        },
        ProjectionExpression: 'catalogId, catalogName, isDeleted',
      }));
      
      const items = queryResult.Items || [];
      console.log(`    Found ${items.length} catalog(s) for account ${accountId}`);
      
      for (const item of items) {
        const catalogId = item.catalogId?.S;
        const catalogName = item.catalogName?.S;
        if (catalogId) {
          try {
            console.log(`      Deleting catalog: ${catalogName} (${catalogId})`);
            await dynamodb.send(new DeleteItemCommand({
              TableName: CATALOGS_TABLE,
              Key: { catalogId: { S: catalogId } },
            }));
            deleted++;
            console.log(`      ✓ Deleted catalog: ${catalogName}`);
          } catch (error) {
            console.error(`    Failed to delete catalog ${catalogName} (${catalogId}):`, error);
          }
        }
      }
    } catch (error) {
      console.error(`  Failed to query catalogs for account ${accountId}:`, error);
    }
  }
  
  console.log(`  Total catalogs deleted: ${deleted}`);
  return deleted;
}

async function cleanupTestCampaigns(profileIds: string[]): Promise<number> {
  console.log('  Querying campaigns table by test user profiles...');
  
  let deleted = 0;
  
  for (const profileId of profileIds) {
    try {
      const queryResult = await dynamodb.send(new QueryCommand({
        TableName: CAMPAIGNS_TABLE,
        KeyConditionExpression: 'profileId = :profileId',
        ExpressionAttributeValues: {
          ':profileId': { S: profileId },
        },
        ProjectionExpression: 'profileId, campaignId, campaignName',
      }));
      
      const items = queryResult.Items || [];
      
      for (const item of items) {
        const profileId = item.profileId?.S;
        const campaignId = item.campaignId?.S;
        const campaignName = item.campaignName?.S;
        
        if (profileId && campaignId) {
          try {
            await dynamodb.send(new DeleteItemCommand({
              TableName: CAMPAIGNS_TABLE,
              Key: {
                profileId: { S: profileId },
                campaignId: { S: campaignId },
              },
            }));
            deleted++;
          } catch (error) {
            console.error(`    Failed to delete campaign ${campaignName} (${campaignId}):`, error);
          }
        }
      }
    } catch (error) {
      console.error(`  Failed to query campaigns for profile ${profileId}:`, error);
    }
  }
  
  return deleted;
}

async function cleanupTestOrders(campaignIds: string[]): Promise<number> {
  console.log('  Querying orders table by test user campaigns...');
  
  let deleted = 0;
  
  for (const campaignId of campaignIds) {
    try {
      const queryResult = await dynamodb.send(new QueryCommand({
        TableName: ORDERS_TABLE,
        KeyConditionExpression: 'campaignId = :campaignId',
        ExpressionAttributeValues: {
          ':campaignId': { S: campaignId },
        },
        ProjectionExpression: 'campaignId, orderId, customerName',
      }));
      
      const items = queryResult.Items || [];
      
      for (const item of items) {
        const campaignId = item.campaignId?.S;
        const orderId = item.orderId?.S;
        const customerName = item.customerName?.S;
        
        if (campaignId && orderId) {
          try {
            await dynamodb.send(new DeleteItemCommand({
              TableName: ORDERS_TABLE,
              Key: {
                campaignId: { S: campaignId },
                orderId: { S: orderId },
              },
            }));
            deleted++;
          } catch (error) {
            console.error(`    Failed to delete order ${customerName} (${orderId}):`, error);
          }
        }
      }
    } catch (error) {
      console.error(`  Failed to query orders for campaign ${campaignId}:`, error);
    }
  }
  
  return deleted;
}

async function cleanupTestShares(profileIds: string[], testAccountIds: string[]): Promise<number> {
  console.log('  Scanning shares table for test account involvement...');
  
  let deleted = 0;
  const testAccountSet = new Set(testAccountIds);
  
  try {
    const scanResult = await dynamodb.send(new ScanCommand({
      TableName: SHARES_TABLE,
      ProjectionExpression: 'profileId, targetAccountId, ownerAccountId, createdByAccountId',
    }));
    
    const items = scanResult.Items || [];
    console.log(`    Found ${items.length} total share(s)`);
    
    for (const item of items) {
      const profileId = item.profileId?.S;
      const targetAccountId = item.targetAccountId?.S;
      const ownerAccountId = item.ownerAccountId?.S;
      const createdByAccountId = item.createdByAccountId?.S;
      
      if (!profileId || !targetAccountId) continue;
      
      const isTestRelated = 
        testAccountSet.has(targetAccountId) ||
        (ownerAccountId && testAccountSet.has(ownerAccountId)) ||
        (createdByAccountId && testAccountSet.has(createdByAccountId));
      
      if (isTestRelated) {
        try {
          await dynamodb.send(new DeleteItemCommand({
            TableName: SHARES_TABLE,
            Key: {
              profileId: { S: profileId },
              targetAccountId: { S: targetAccountId },
            },
          }));
          deleted++;
        } catch (error) {
          console.error(`    Failed to delete share ${profileId}/${targetAccountId}:`, error);
        }
      }
    }
  } catch (error) {
    console.error(`  Failed to scan shares:`, error);
  }
  
  return deleted;
}

async function cleanupTestInvites(profileIds: string[], testAccountIds: string[]): Promise<number> {
  console.log('  Scanning invites table for test account involvement...');
  
  let deleted = 0;
  const testAccountSet = new Set(testAccountIds);
  const testProfileIdsWithPrefix = new Set(profileIds.map(id => `PROFILE#${id}`));
  
  try {
    const scanResult = await dynamodb.send(new ScanCommand({
      TableName: INVITES_TABLE,
      ProjectionExpression: 'inviteCode, profileId',
    }));
    
    const items = scanResult.Items || [];
    console.log(`    Found ${items.length} total invite(s)`);
    
    for (const item of items) {
      const inviteCode = item.inviteCode?.S;
      const profileIdWithPrefix = item.profileId?.S;
      
      if (!inviteCode || !profileIdWithPrefix) continue;
      
      if (testProfileIdsWithPrefix.has(profileIdWithPrefix)) {
        try {
          await dynamodb.send(new DeleteItemCommand({
            TableName: INVITES_TABLE,
            Key: {
              inviteCode: { S: inviteCode },
            },
          }));
          deleted++;
        } catch (error) {
          console.error(`    Failed to delete invite ${inviteCode}:`, error);
        }
      }
    }
  } catch (error) {
    console.error(`  Failed to scan invites:`, error);
  }
  
  return deleted;
}

async function cleanupOrphanedShares(testProfileIds: string[]): Promise<number> {
  console.log('  Checking for orphaned shares from deleted test profiles...');
  let deleted = 0;
  
  const testProfileIdsWithPrefix = new Set(testProfileIds.map(id => `PROFILE#${id}`));
  
  try {
    for (const profileIdWithPrefix of testProfileIdsWithPrefix) {
      try {
        const queryResult = await dynamodb.send(new QueryCommand({
          TableName: SHARES_TABLE,
          KeyConditionExpression: 'profileId = :profileId',
          ExpressionAttributeValues: {
            ':profileId': { S: profileIdWithPrefix },
          },
          ProjectionExpression: 'profileId, targetAccountId',
        }));
        
        const shares = queryResult.Items || [];
        
        for (const share of shares) {
          const targetAccountId = share.targetAccountId?.S;
          
          if (profileIdWithPrefix && targetAccountId) {
            console.log(`    Deleting orphaned share: ${profileIdWithPrefix} → ${targetAccountId}`);
            await dynamodb.send(new DeleteItemCommand({
              TableName: SHARES_TABLE,
              Key: {
                profileId: { S: profileIdWithPrefix },
                targetAccountId: { S: targetAccountId },
              },
            }));
            deleted++;
          }
        }
      } catch (error) {
        console.error(`    Failed to check/delete shares for ${profileIdWithPrefix}:`, error);
      }
    }
  } catch (error) {
    console.error('  Failed to query orphaned shares:', error);
  }
  
  console.log(`    Deleted ${deleted} orphaned test share(s)`);
  return deleted;
}

async function cleanupAllOrphanedShares(dryRun: boolean = true, maxDeletions: number = 100): Promise<number> {
  console.log(`  ${dryRun ? '[DRY RUN]' : ''} Scanning ALL shares for orphaned records...`);
  let deleted = 0;
  let checked = 0;
  
  try {
    console.log('    Loading all profiles...');
    const validProfileIds = new Set<string>();
    const profilesScanResult = await dynamodb.send(new ScanCommand({
      TableName: PROFILES_TABLE,
      ProjectionExpression: 'profileId',
    }));
    for (const profile of profilesScanResult.Items || []) {
      const profileId = profile.profileId?.S;
      if (profileId) {
        validProfileIds.add(profileId);
      }
    }
    console.log(`    Found ${validProfileIds.size} valid profile(s)`);
    
    console.log('    Loading all accounts...');
    const validAccountIds = new Set<string>();
    const accountsScanResult = await dynamodb.send(new ScanCommand({
      TableName: ACCOUNTS_TABLE,
      ProjectionExpression: 'accountId',
    }));
    for (const account of accountsScanResult.Items || []) {
      const accountId = account.accountId?.S;
      if (accountId) {
        validAccountIds.add(accountId);
      }
    }
    console.log(`    Found ${validAccountIds.size} valid account(s)`);
    
    const sharesScanResult = await dynamodb.send(new ScanCommand({
      TableName: SHARES_TABLE,
      ProjectionExpression: 'profileId, targetAccountId, createdBy',
    }));
    
    const shares = sharesScanResult.Items || [];
    console.log(`    Found ${shares.length} total share(s) to validate`);
    
    for (const share of shares) {
      const profileIdWithPrefix = share.profileId?.S;
      const targetAccountId = share.targetAccountId?.S;
      const createdBy = share.createdBy?.S;
      
      if (!profileIdWithPrefix || !targetAccountId) continue;
      
      checked++;
      
      let isOrphaned = false;
      let reason = '';
      
      if (!validProfileIds.has(profileIdWithPrefix)) {
        isOrphaned = true;
        reason = 'profile not found';
      } else if (!validAccountIds.has(targetAccountId)) {
        isOrphaned = true;
        reason = `target account ${targetAccountId} not found`;
      } else if (createdBy && !validAccountIds.has(createdBy)) {
        isOrphaned = true;
        reason = `creator account ${createdBy} not found`;
      }
      
      if (isOrphaned) {
        console.log(`    ${dryRun ? 'WOULD DELETE' : 'DELETING'} orphaned share: ${profileIdWithPrefix} → ${targetAccountId} (${reason})`);
        
        if (!dryRun && deleted < maxDeletions) {
          try {
            await dynamodb.send(new DeleteItemCommand({
              TableName: SHARES_TABLE,
              Key: {
                profileId: { S: profileIdWithPrefix },
                targetAccountId: { S: targetAccountId },
              },
            }));
            deleted++;
          } catch (error) {
            console.error(`    Failed to delete share ${profileIdWithPrefix}/${targetAccountId}:`, error);
          }
        } else if (dryRun) {
          deleted++;
        }
        
        if (deleted >= maxDeletions) {
          console.log(`    ⚠️  Reached max deletions limit (${maxDeletions}), stopping`);
          break;
        }
      }
    }
    
    console.log(`    Checked ${checked} share(s), ${dryRun ? 'would delete' : 'deleted'} ${deleted}`);
  } catch (error) {
    console.error('  Failed to scan shares:', error);
  }
  
  return deleted;
}

async function cleanupOrphanedOrders(): Promise<number> {
  console.log('  Scanning for orphaned orders...');
  let deleted = 0;
  
  try {
    const validCampaignIds = new Set<string>();
    const campaignsResult = await dynamodb.send(new ScanCommand({
      TableName: CAMPAIGNS_TABLE,
      ProjectionExpression: 'campaignId',
    }));
    
    for (const campaign of campaignsResult.Items || []) {
      const campaignId = campaign.campaignId?.S;
      if (campaignId) {
        validCampaignIds.add(campaignId);
      }
    }
    
    console.log(`    Found ${validCampaignIds.size} valid campaign(s)`);
    
    const scanResult = await dynamodb.send(new ScanCommand({
      TableName: ORDERS_TABLE,
      ProjectionExpression: 'campaignId, orderId',
    }));
    
    const orders = scanResult.Items || [];
    console.log(`    Found ${orders.length} total order(s)`);
    
    for (const order of orders) {
      const campaignId = order.campaignId?.S;
      const orderId = order.orderId?.S;
      
      if (!campaignId || !orderId) continue;
      
      if (!validCampaignIds.has(campaignId)) {
        console.log(`    Deleting orphaned order: ${orderId} (campaign ${campaignId})`);
        try {
          await dynamodb.send(new DeleteItemCommand({
            TableName: ORDERS_TABLE,
            Key: {
              campaignId: { S: campaignId },
              orderId: { S: orderId },
            },
          }));
          deleted++;
        } catch (error) {
          console.error(`    Failed to delete order ${orderId}:`, error);
        }
      }
    }
  } catch (error) {
    console.error('  Failed to scan orders:', error);
  }
  
  return deleted;
}

async function cleanupOrphanedInvites(testProfileIds: string[]): Promise<number> {
  console.log('  Checking for orphaned invites from deleted test profiles...');
  let deleted = 0;
  
  const testProfileIdsWithPrefix = new Set(testProfileIds.map(id => `PROFILE#${id}`));
  
  try {
    for (const profileIdWithPrefix of testProfileIdsWithPrefix) {
      try {
        const queryResult = await dynamodb.send(new QueryCommand({
          TableName: INVITES_TABLE,
          IndexName: 'profileId-index',
          KeyConditionExpression: 'profileId = :profileId',
          ExpressionAttributeValues: {
            ':profileId': { S: profileIdWithPrefix },
          },
          ProjectionExpression: 'inviteCode',
        }));
        
        const invites = queryResult.Items || [];
        
        for (const invite of invites) {
          const inviteCode = invite.inviteCode?.S;
          
          if (inviteCode) {
            console.log(`    Deleting orphaned invite: ${inviteCode} (profile ${profileIdWithPrefix} not found)`);
            try {
              await dynamodb.send(new DeleteItemCommand({
                TableName: INVITES_TABLE,
                Key: {
                  inviteCode: { S: inviteCode },
                },
              }));
              deleted++;
            } catch (error) {
              console.error(`    Failed to delete invite ${inviteCode}:`, error);
            }
          }
        }
      } catch (error) {
        console.error(`    Failed to query invites for ${profileIdWithPrefix}:`, error);
      }
    }
  } catch (error) {
    console.error('  Failed to query orphaned invites:', error);
  }
  
  console.log(`    Deleted ${deleted} orphaned test invite(s)`);
  return deleted;
}

async function cleanupAllOrphanedInvites(dryRun: boolean = true, maxDeletions: number = 100): Promise<number> {
  console.log(`  ${dryRun ? '[DRY RUN]' : ''} Scanning ALL invites for orphaned records...`);
  let deleted = 0;
  let checked = 0;
  
  try {
    console.log('    Loading all profiles...');
    const profileToOwner = new Map<string, string>();
    const profilesScanResult = await dynamodb.send(new ScanCommand({
      TableName: PROFILES_TABLE,
      ProjectionExpression: 'profileId, ownerAccountId',
    }));
    for (const profile of profilesScanResult.Items || []) {
      const profileId = profile.profileId?.S;
      const ownerAccountId = profile.ownerAccountId?.S;
      if (profileId && ownerAccountId) {
        profileToOwner.set(profileId, ownerAccountId);
      }
    }
    console.log(`    Found ${profileToOwner.size} valid profile(s)`);
    
    console.log('    Loading all accounts...');
    const validAccountIds = new Set<string>();
    const accountsScanResult = await dynamodb.send(new ScanCommand({
      TableName: ACCOUNTS_TABLE,
      ProjectionExpression: 'accountId',
    }));
    for (const account of accountsScanResult.Items || []) {
      const accountId = account.accountId?.S;
      if (accountId) {
        validAccountIds.add(accountId);
      }
    }
    console.log(`    Found ${validAccountIds.size} valid account(s)`);
    
    const invitesScanResult = await dynamodb.send(new ScanCommand({
      TableName: INVITES_TABLE,
      ProjectionExpression: 'inviteCode, profileId',
    }));
    
    const invites = invitesScanResult.Items || [];
    console.log(`    Found ${invites.length} total invite(s) to validate`);
    
    for (const invite of invites) {
      const inviteCode = invite.inviteCode?.S;
      const profileIdWithPrefix = invite.profileId?.S;
      
      if (!inviteCode || !profileIdWithPrefix) continue;
      
      checked++;
      
      let isOrphaned = false;
      let reason = '';
      
      const ownerAccountId = profileToOwner.get(profileIdWithPrefix);
      
      if (!ownerAccountId) {
        isOrphaned = true;
        reason = `profile ${profileIdWithPrefix} not found`;
      } else if (!validAccountIds.has(ownerAccountId)) {
        isOrphaned = true;
        reason = `owner account ${ownerAccountId} not found`;
      }
      
      if (isOrphaned) {
        console.log(`    ${dryRun ? 'WOULD DELETE' : 'DELETING'} orphaned invite: ${inviteCode} (${reason})`);
        
        if (!dryRun && deleted < maxDeletions) {
          try {
            await dynamodb.send(new DeleteItemCommand({
              TableName: INVITES_TABLE,
              Key: {
                inviteCode: { S: inviteCode },
              },
            }));
            deleted++;
          } catch (error) {
            console.error(`    Failed to delete invite ${inviteCode}:`, error);
          }
        } else if (dryRun) {
          deleted++;
        }
        
        if (deleted >= maxDeletions) {
          console.log(`    ⚠️  Reached max deletions limit (${maxDeletions}), stopping`);
          break;
        }
      }
    }
    
    console.log(`    Checked ${checked} invite(s), ${dryRun ? 'would delete' : 'deleted'} ${deleted}`);
  } catch (error) {
    console.error('  Failed to scan invites:', error);
  }
  
  return deleted;
}

async function cleanupEmptyCampaigns(): Promise<number> {
  console.log('  Scanning for empty campaigns...');
  let deleted = 0;
  
  try {
    const scanResult = await dynamodb.send(new ScanCommand({
      TableName: CAMPAIGNS_TABLE,
      ProjectionExpression: 'campaignId, profileId',
    }));
    
    const campaigns = scanResult.Items || [];
    console.log(`    Found ${campaigns.length} total campaign(s)`);
    
    for (const campaign of campaigns) {
      const campaignId = campaign.campaignId?.S;
      const profileId = campaign.profileId?.S;
      
      if (!campaignId || !profileId) continue;
      
      try {
        const ordersResult = await dynamodb.send(new QueryCommand({
          TableName: ORDERS_TABLE,
          KeyConditionExpression: 'campaignId = :campaignId',
          ExpressionAttributeValues: {
            ':campaignId': { S: campaignId },
          },
          ProjectionExpression: 'orderId',
          Limit: 1,
        }));
        
        if (!ordersResult.Items || ordersResult.Items.length === 0) {
          console.log(`    Deleting empty campaign: ${campaignId}`);
          await dynamodb.send(new DeleteItemCommand({
            TableName: CAMPAIGNS_TABLE,
            Key: {
              profileId: { S: profileId },
              campaignId: { S: campaignId },
            },
          }));
          deleted++;
        }
      } catch (error) {
        console.error(`    Failed to check/delete campaign ${campaignId}:`, error);
      }
    }
  } catch (error) {
    console.error('  Failed to scan campaigns:', error);
  }
  
  return deleted;
}

export default async function globalTeardown(): Promise<void> {
  console.log('\n🧹 Running global test cleanup...');

  const failures: string[] = [];
  const counts: Array<[string, number | null]> = [];
  const formatCount = (count: number | null): string => (count === null ? 'FAILED' : String(count));

  const runStage = async (name: string, stage: () => Promise<number>): Promise<number | null> => {
    try {
      return await stage();
    } catch (error) {
      console.error(`❌ Cleanup stage '${name}' failed:`, error);
      failures.push(`${name}: ${error instanceof Error ? error.message : String(error)}`);
      return null;
    }
  };

  const smokeUsersDeleted = await runStage('cleanupUnconfirmedSmokeUsers', cleanupUnconfirmedSmokeUsers);

  let testAccountIds: string[] = [];
  try {
    testAccountIds = await getTestAccountIds();
    console.log(`  Found ${testAccountIds.length} test account(s)`);
  } catch (error) {
    console.error("❌ Cleanup stage 'getTestAccountIds' failed:", error);
    failures.push(`getTestAccountIds: ${error instanceof Error ? error.message : String(error)}`);
  }

  let dryRun = process.env.DRY_RUN !== 'false';

  if (testAccountIds.length === 0) {
    console.log('⚠️  No test accounts found, skipping DynamoDB cleanup');
  } else {
    const profileIds: string[] = [];
    try {
      console.log('  Collecting test user profiles...');
      for (const accountId of testAccountIds) {
        const queryResult = await dynamodb.send(new QueryCommand({
          TableName: PROFILES_TABLE,
          KeyConditionExpression: 'ownerAccountId = :ownerAccountId',
          ExpressionAttributeValues: {
            ':ownerAccountId': { S: accountId },
          },
          ProjectionExpression: 'profileId',
        }));
        const items = queryResult.Items || [];
        profileIds.push(...items.map(item => item.profileId?.S).filter(Boolean) as string[]);
      }
      console.log(`    Found ${profileIds.length} profile(s)`);
    } catch (error) {
      console.error("❌ Cleanup stage 'collectTestProfiles' failed:", error);
      failures.push(`collectTestProfiles: ${error instanceof Error ? error.message : String(error)}`);
    }

    const campaignIds: string[] = [];
    try {
      console.log('  Collecting test user campaigns...');
      for (const profileId of profileIds) {
        const queryResult = await dynamodb.send(new QueryCommand({
          TableName: CAMPAIGNS_TABLE,
          KeyConditionExpression: 'profileId = :profileId',
          ExpressionAttributeValues: {
            ':profileId': { S: profileId },
          },
          ProjectionExpression: 'campaignId',
        }));
        const items = queryResult.Items || [];
        campaignIds.push(...items.map(item => item.campaignId?.S).filter(Boolean) as string[]);
      }
      console.log(`    Found ${campaignIds.length} campaign(s)`);
    } catch (error) {
      console.error("❌ Cleanup stage 'collectTestCampaigns' failed:", error);
      failures.push(`collectTestCampaigns: ${error instanceof Error ? error.message : String(error)}`);
    }

    counts.push(['Orders', await runStage('cleanupTestOrders', () => cleanupTestOrders(campaignIds))]);
    counts.push(['Invites', await runStage('cleanupTestInvites', () => cleanupTestInvites(profileIds, testAccountIds))]);
    counts.push(['Shares', await runStage('cleanupTestShares', () => cleanupTestShares(profileIds, testAccountIds))]);
    counts.push(['Campaigns', await runStage('cleanupTestCampaigns', () => cleanupTestCampaigns(profileIds))]);
    counts.push(['Catalogs', await runStage('cleanupTestCatalogs', cleanupTestCatalogs)]);
    counts.push(['Shared Campaigns', await runStage('cleanupSharedCampaigns', cleanupSharedCampaigns)]);
    counts.push(['SellerProfiles', await runStage('cleanupTestProfiles', cleanupTestProfiles)]);

    console.log('\n  Cleaning up orphaned test data...');
    counts.push(['Orphaned Shares (test)', await runStage('cleanupOrphanedShares', () => cleanupOrphanedShares(profileIds))]);
    counts.push(['Orphaned Orders', await runStage('cleanupOrphanedOrders', cleanupOrphanedOrders)]);
    counts.push(['Orphaned Invites (test)', await runStage('cleanupOrphanedInvites', () => cleanupOrphanedInvites(profileIds))]);
    counts.push(['Empty Campaigns', await runStage('cleanupEmptyCampaigns', cleanupEmptyCampaigns)]);

    const maxDeletions = parseInt(process.env.MAX_DELETIONS || '100', 10);

    console.log('\n  Cleaning up ALL orphaned data (not just test data)...');
    if (dryRun) {
      console.log('  ⚠️  DRY RUN MODE - No actual deletions will occur');
      console.log('  ℹ️  Set DRY_RUN=false to actually delete orphaned data');
    }
    counts.push(['Orphaned Shares (all)', await runStage('cleanupAllOrphanedShares', () => cleanupAllOrphanedShares(dryRun, maxDeletions))]);
    counts.push(['Orphaned Invites (all)', await runStage('cleanupAllOrphanedInvites', () => cleanupAllOrphanedInvites(dryRun, maxDeletions))]);
  }

  console.log(`${failures.length === 0 ? '✅' : '⚠️'} Global cleanup complete:`);
  for (const [label, count] of counts) {
    const suffix = label === 'Orphaned Shares (all)' || label === 'Orphaned Invites (all)'
      ? `${dryRun ? 'would be' : ''} deleted`
      : 'deleted';
    console.log(`   - ${label}: ${formatCount(count)} ${suffix}`);
  }
  console.log(`   - Cognito smoke+ users (any status): ${formatCount(smokeUsersDeleted)} deleted`);
  console.log('   - Account records: preserved (not deleted)');
  console.log('   - Cognito users: preserved (except smoke+ test users)');

  if (failures.length > 0) {
    const failOnCleanupError = ['1', 'true', 'yes'].includes(
      (process.env.E2E_FAIL_ON_CLEANUP_ERROR || '').toLowerCase(),
    );
    const summary =
      `Global cleanup incomplete — ${failures.length} stage(s) failed:\n  - ${failures.join('\n  - ')}`;
    if (failOnCleanupError) {
      throw new Error(summary);
    }
    console.warn(`⚠️  ${summary}`);
    console.warn(
      '   E2E_FAIL_ON_CLEANUP_ERROR is not set; treating cleanup failures as warnings.',
    );
  }
}
