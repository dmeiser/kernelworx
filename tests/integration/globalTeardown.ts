/**
 * Global teardown for integration tests.
 * 
 * This file runs AFTER all test suites complete (or if tests are interrupted).
 * It cleans up any orphaned test data that wasn't deleted by individual tests.
 * 
 * Why this exists:
 * - When tests fail, their afterAll cleanup code may not run
 * - When tests are interrupted (Ctrl+C), cleanup doesn't happen
 * - Leftover rows can block future test runs
 */

import { DynamoDBClient, ScanCommand, DeleteItemCommand, QueryCommand, GetItemCommand } from '@aws-sdk/client-dynamodb';
import type { AttributeValue } from '@aws-sdk/client-dynamodb';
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
    // fall through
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

/** A DynamoDB fault whose target table does not exist on this stack. */
function isResourceNotFound(error: unknown): boolean {
  return (
    typeof error === 'object' &&
    error !== null &&
    'name' in error &&
    (error as { name?: string }).name === 'ResourceNotFoundException'
  );
}

// Table names from environment or derived from E2E_BASE_URL + TEST_REGION
const PROFILES_TABLE = resolveTableName('PROFILES');
const CAMPAIGNS_TABLE = resolveTableName('CAMPAIGNS');
const ORDERS_TABLE = resolveTableName('ORDERS');
const CATALOGS_TABLE = resolveTableName('CATALOGS');
const SHARES_TABLE = resolveTableName('SHARES');
const INVITES_TABLE = resolveTableName('INVITES');
const ACCOUNTS_TABLE = resolveTableName('ACCOUNTS');
// The units tables resolve through the same convention as every other table;
// stacks that predate them skip the units stage cleanly (the
// ResourceNotFoundException guards in cleanupTestUnits / purgePartition).
const UNITS_TABLE = resolveTableName('UNITS');
const UNIT_CAMPAIGN_LEDGER_TABLE = resolveTableName('UNIT_CAMPAIGN_LEDGER');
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

// Test user emails (from .env)
const TEST_USER_EMAILS = [
  process.env.TEST_OWNER_EMAIL,
  process.env.TEST_CONTRIBUTOR_EMAIL,
  process.env.TEST_READONLY_EMAIL,
  process.env.TEST_SMOKE_EMAIL,
].filter(Boolean) as string[];

// Cache for test account IDs (populated on first use)
let TEST_ACCOUNT_IDS: string[] = [];

/**
 * Get account IDs for test users by looking up their emails.
 * Results are cached to avoid repeated queries.
 */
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

async function cleanupTestProfiles(): Promise<number> {
  console.log('  Querying profiles table by test user ownership...');
  
  const testAccountIds = await getTestAccountIds();
  let deleted = 0;
  
  // Query profiles for each test account (V2 schema: PK=ownerAccountId, SK=profileId)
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
  
  // Query catalogs for each test account using ownerAccountId-index GSI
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
            // HARD DELETE - remove from DynamoDB entirely (not soft delete)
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
  
  // Query campaigns for each test user profile (PK=profileId)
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
  
  // Query orders for each test user campaign (PK=campaignId)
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
    // Scan all shares and delete if ANY account ID is a test account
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
      
      // Delete if ANY of these accounts is a test account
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
    // Scan all invites and delete if profile belongs to test account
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
      
      // Delete if profile is owned by test account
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

/**
 * Clean up orphaned shares (shares referencing non-existent TEST profiles)
 * Only deletes shares for profiles that were owned by test accounts
 */
async function cleanupOrphanedShares(testProfileIds: string[]): Promise<number> {
  console.log('  Checking for orphaned shares from deleted test profiles...');
  let deleted = 0;
  
  // Build set of test profile IDs with PROFILE# prefix
  const testProfileIdsWithPrefix = new Set(testProfileIds.map(id => `PROFILE#${id}`));
  
  try {
    // Only query shares for test profiles that were collected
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
        
        // If we found shares, the profile was already deleted but shares remain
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

/**
 * Clean up ALL orphaned shares (shares where profile or account doesn't exist).
 * 
 * A share is orphaned if:
 * 1. The profileId doesn't exist in the profiles table
 * 2. The targetAccountId doesn't exist in the accounts table
 * 3. The createdBy accountId doesn't exist in the accounts table (if present)
 * 
 * @param dryRun If true, only reports what would be deleted without actually deleting
 * @param maxDeletions Maximum number of shares to delete in one run (safety limit)
 */
async function cleanupAllOrphanedShares(dryRun: boolean = true, maxDeletions: number = 100): Promise<number> {
  console.log(`  ${dryRun ? '[DRY RUN]' : ''} Scanning ALL shares for orphaned records...`);
  let deleted = 0;
  let checked = 0;
  
  try {
    // Step 1: Load all valid profileIds
    console.log('    Loading all profiles...');
    const validProfileIds = new Set<string>();
    const profilesScanResult = await dynamodb.send(new ScanCommand({
      TableName: PROFILES_TABLE,
      ProjectionExpression: 'profileId',
    }));
    for (const profile of profilesScanResult.Items || []) {
      const profileId = profile.profileId?.S;  // This includes PROFILE# prefix
      if (profileId) {
        validProfileIds.add(profileId);
      }
    }
    console.log(`    Found ${validProfileIds.size} valid profile(s)`);
    
    // Step 2: Load all valid accountIds
    console.log('    Loading all accounts...');
    const validAccountIds = new Set<string>();
    const accountsScanResult = await dynamodb.send(new ScanCommand({
      TableName: ACCOUNTS_TABLE,
      ProjectionExpression: 'accountId',
    }));
    for (const account of accountsScanResult.Items || []) {
      const accountId = account.accountId?.S;  // This includes ACCOUNT# prefix
      if (accountId) {
        validAccountIds.add(accountId);
      }
    }
    console.log(`    Found ${validAccountIds.size} valid account(s)`);
    
    // Step 3: Scan all shares and check validity
    const sharesScanResult = await dynamodb.send(new ScanCommand({
      TableName: SHARES_TABLE,
      ProjectionExpression: 'profileId, targetAccountId, createdBy',
    }));
    
    const shares = sharesScanResult.Items || [];
    console.log(`    Found ${shares.length} total share(s) to validate`);
    
    for (const share of shares) {
      const profileIdWithPrefix = share.profileId?.S;  // This includes PROFILE# prefix
      const targetAccountId = share.targetAccountId?.S;  // This includes ACCOUNT# prefix
      const createdBy = share.createdBy?.S;
      
      if (!profileIdWithPrefix || !targetAccountId) continue;
      
      checked++;
      
      // Check if share is orphaned - NO LONGER strip prefixes!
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
          deleted++; // Count what would be deleted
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

/**
 * Clean up orphaned orders (orders referencing non-existent campaigns).
 *
 * ONLY orders belonging to the supplied test profiles are considered: an
 * order is deleted when its profileId is one of the test profiles AND its
 * campaignId no longer exists. Orders belonging to any other profile — or
 * carrying no profileId at all — are never touched, because real Show & Sell
 * Scouts legitimately hold campaigns (including campaigns with zero orders).
 */
async function cleanupOrphanedOrders(testProfileIds: string[]): Promise<number> {
  console.log('  Scanning for orphaned orders (test profiles only)...');
  let deleted = 0;

  // Build the set of test profile IDs in both the raw and PROFILE#-prefixed
  // forms; an id that already carries the prefix must not be doubled.
  const testProfileIdSet = new Set<string>();
  for (const id of testProfileIds) {
    if (!id) continue;
    testProfileIdSet.add(id);
    testProfileIdSet.add(id.startsWith('PROFILE#') ? id : `PROFILE#${id}`);
  }

  if (testProfileIdSet.size === 0) {
    console.log('    No test profile IDs supplied, skipping orphaned order scan');
    return 0;
  }

  try {
    // First, paginate all campaigns to build a set of valid campaignIds.
    const validCampaignIds = new Set<string>();
    let campaignsStartKey: Record<string, AttributeValue> | undefined = undefined;
    do {
      const campaignsResult = await dynamodb.send(new ScanCommand({
        TableName: CAMPAIGNS_TABLE,
        ProjectionExpression: 'campaignId',
        ...(campaignsStartKey ? { ExclusiveStartKey: campaignsStartKey } : {}),
      }));

      for (const campaign of campaignsResult.Items || []) {
        const campaignId = campaign.campaignId?.S;
        if (campaignId) {
          validCampaignIds.add(campaignId);
        }
      }
      campaignsStartKey = campaignsResult.LastEvaluatedKey;
    } while (campaignsStartKey);

    console.log(`    Found ${validCampaignIds.size} valid campaign(s)`);

    // Paginate all orders, deleting only test-profile orders whose campaign is gone.
    let ordersStartKey: Record<string, AttributeValue> | undefined = undefined;
    let scannedOrders = 0;
    do {
      const ordersResult = await dynamodb.send(new ScanCommand({
        TableName: ORDERS_TABLE,
        ProjectionExpression: 'campaignId, orderId, profileId',
        ...(ordersStartKey ? { ExclusiveStartKey: ordersStartKey } : {}),
      }));

      const orders = ordersResult.Items || [];
      scannedOrders += orders.length;

      // Check each order to see if it belongs to a test profile and its
      // campaign still exists.
      for (const order of orders) {
        const campaignId = order.campaignId?.S;
        const orderId = order.orderId?.S;
        const profileId = order.profileId?.S;

        // Never delete orders not owned by a test profile, or orders with no
        // profileId at all.
        if (!campaignId || !orderId || !profileId) continue;
        if (!testProfileIdSet.has(profileId)) continue;

        if (!validCampaignIds.has(campaignId)) {
          // Campaign doesn't exist - orphaned order on a test profile!
          console.log(`    Deleting orphaned test order: ${orderId} (campaign ${campaignId})`);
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
      ordersStartKey = ordersResult.LastEvaluatedKey;
    } while (ordersStartKey);

    console.log(`    Scanned ${scannedOrders} order(s), deleted ${deleted} orphaned test order(s)`);
  } catch (error) {
    console.error('  Failed to scan orders:', error);
  }

  return deleted;
}

/**
 * Clean up orphaned invites (invites referencing non-existent TEST profiles)
 * Only deletes invites for profiles that were owned by test accounts
 */
async function cleanupOrphanedInvites(testProfileIds: string[]): Promise<number> {
  console.log('  Checking for orphaned invites from deleted test profiles...');
  let deleted = 0;
  
  // Build set of test profile IDs with PROFILE# prefix
  const testProfileIdsWithPrefix = new Set(testProfileIds.map(id => `PROFILE#${id}`));
  
  try {
    // Only query invites for test profiles using the profileId-index GSI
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
        
        // If we found invites, the profile was already deleted but invites remain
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

/**
 * Clean up ALL orphaned invites (invites where profile or owner account doesn't exist).
 * 
 * An invite is orphaned if:
 * 1. The profileId doesn't exist in the profiles table
 * 2. The ownerAccountId (of the profile) doesn't exist in the accounts table
 * 
 * @param dryRun If true, only reports what would be deleted without actually deleting
 * @param maxDeletions Maximum number of invites to delete in one run (safety limit)
 */
async function cleanupAllOrphanedInvites(dryRun: boolean = true, maxDeletions: number = 100): Promise<number> {
  console.log(`  ${dryRun ? '[DRY RUN]' : ''} Scanning ALL invites for orphaned records...`);
  let deleted = 0;
  let checked = 0;
  
  try {
    // Step 1: Load all valid profileIds with their ownerAccountIds
    console.log('    Loading all profiles...');
    const profileToOwner = new Map<string, string>();
    const profilesScanResult = await dynamodb.send(new ScanCommand({
      TableName: PROFILES_TABLE,
      ProjectionExpression: 'profileId, ownerAccountId',
    }));
    for (const profile of profilesScanResult.Items || []) {
      const profileId = profile.profileId?.S;  // This includes PROFILE# prefix
      const ownerAccountId = profile.ownerAccountId?.S;  // This includes ACCOUNT# prefix
      if (profileId && ownerAccountId) {
        profileToOwner.set(profileId, ownerAccountId);
      }
    }
    console.log(`    Found ${profileToOwner.size} valid profile(s)`);
    
    // Step 2: Load all valid accountIds
    console.log('    Loading all accounts...');
    const validAccountIds = new Set<string>();
    const accountsScanResult = await dynamodb.send(new ScanCommand({
      TableName: ACCOUNTS_TABLE,
      ProjectionExpression: 'accountId',
    }));
    for (const account of accountsScanResult.Items || []) {
      const accountId = account.accountId?.S;  // This includes ACCOUNT# prefix
      if (accountId) {
        validAccountIds.add(accountId);
      }
    }
    console.log(`    Found ${validAccountIds.size} valid account(s)`);
    
    // Step 3: Scan all invites and check validity
    const invitesScanResult = await dynamodb.send(new ScanCommand({
      TableName: INVITES_TABLE,
      ProjectionExpression: 'inviteCode, profileId',
    }));
    
    const invites = invitesScanResult.Items || [];
    console.log(`    Found ${invites.length} total invite(s) to validate`);
    
    for (const invite of invites) {
      const inviteCode = invite.inviteCode?.S;
      const profileIdWithPrefix = invite.profileId?.S;  // This includes PROFILE# prefix
      
      if (!inviteCode || !profileIdWithPrefix) continue;
      
      checked++;
      
      // Check if invite is orphaned - NO LONGER strip prefix!
      let isOrphaned = false;
      let reason = '';
      
      const ownerAccountId = profileToOwner.get(profileIdWithPrefix);
      
      if (!ownerAccountId) {
        // Profile doesn't exist
        isOrphaned = true;
        reason = `profile ${profileIdWithPrefix} not found`;
      } else if (!validAccountIds.has(ownerAccountId)) {
        // Owner account doesn't exist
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
          deleted++; // Count what would be deleted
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

/**
 * Query every row of one partition (paginating) and delete each item by its
 * full pk/sk key.  Used for unit and ledger partition sweeps.  The optional
 * ``onItem`` hook runs for every row before its delete, letting the caller
 * harvest the pointer/guard partitions the swept rows reference.  A table
 * that does not exist on this stack (ResourceNotFoundException) is a clean
 * skip: stacks that predate the units tables never fail teardown.
 */
async function purgePartition(
  tableName: string,
  pk: string,
  onItem?: (item: Record<string, AttributeValue>) => void,
): Promise<number> {
  let deleted = 0;

  try {
    let response = await dynamodb.send(new QueryCommand({
      TableName: tableName,
      KeyConditionExpression: 'pk = :pk',
      ExpressionAttributeValues: {
        ':pk': { S: pk },
      },
    }));

    while (true) {
      const items = response.Items || [];
      for (const item of items) {
        if (onItem) onItem(item);
        const itemPk = item.pk?.S;
        const itemSk = item.sk?.S;
        if (itemPk && itemSk) {
          try {
            await dynamodb.send(new DeleteItemCommand({
              TableName: tableName,
              Key: {
                pk: { S: itemPk },
                sk: { S: itemSk },
              },
            }));
            deleted++;
          } catch (error) {
            console.error(`    Failed to delete ${tableName} row (${itemPk} / ${itemSk}):`, error);
          }
        }
      }
      const nextKey = response.LastEvaluatedKey;
      if (!nextKey) break;
      response = await dynamodb.send(new QueryCommand({
        TableName: tableName,
        KeyConditionExpression: 'pk = :pk',
        ExpressionAttributeValues: {
          ':pk': { S: pk },
        },
        ExclusiveStartKey: nextKey,
      }));
    }
  } catch (error) {
    if (isResourceNotFound(error)) {
      console.log(`  Table ${tableName} does not exist on this stack, skipping its ${pk} partition`);
      return 0;
    }
    throw error;
  }

  return deleted;
}

/**
 * Sweep the units and unit-campaign-ledger rows owned by the test accounts.
 *
 * Only GRANT rows carry both accountId and unitId, so the GSI query discovers
 * each test account's units.  Per unit, every row of the UNIT# partition is
 * read and deleted while it harvests the pointer/guard partitions that row
 * names:
 *
 * - ``UC#`` campaign rows (no ``#MEMBER#``) name the ledger partition to
 *   purge (ledgerPk = UC#<unitId>#<sk minus 'UC#'>) and, through their
 *   ``joinCode``, the ``JOIN#<code>`` pointer partition on the units table.
 * - ``UC#...#MEMBER#`` rows name the ``CAMPAIGN_JOIN#<campaignId>`` guard
 *   partition on the units table and the ``SCOUT_COMMIT#<profileId>``
 *   partition on the ledger.
 * - ``INVITE#`` rows are pointer partitions themselves: their sort key
 *   (``INVITE#<code>``) is the pointer partition's exact pk on the units
 *   table.
 *
 * Purging each ``UC#<unitId>#<uuid>`` ledger partition harvests the pointer
 * partitions its rows name before those rows are deleted: ``EVENT#`` rows
 * name ``EVENT_LOOKUP#<showAndSellId>``, ``WE_OWE#`` rows name
 * ``WE_OWE_LOOKUP#<weOweId>``, and ``SIGNUP#`` rows name
 * ``SCOUT_COMMIT#<profileId>`` — all on the ledger table.  Every harvested
 * secondary partition is purged after the sweep that found it.  A stack
 * without the units tables (ResourceNotFoundException) skips this stage
 * cleanly instead of failing teardown.
 */
async function cleanupTestUnits(): Promise<number> {
  const testAccountIds = await getTestAccountIds();
  if (testAccountIds.length === 0) {
    console.log('  No test accounts found, skipping units cleanup');
    return 0;
  }

  console.log('  Cleaning up test units and their ledger rows...');
  let deleted = 0;

  try {
    for (const accountId of testAccountIds) {
      let discovery = await dynamodb.send(new QueryCommand({
        TableName: UNITS_TABLE,
        IndexName: 'accountId-unitId-index',
        KeyConditionExpression: 'accountId = :accountId',
        FilterExpression: 'begins_with(#sk, :grantPrefix)',
        ExpressionAttributeNames: {
          '#sk': 'sk',
        },
        ExpressionAttributeValues: {
          ':accountId': { S: accountId },
          ':grantPrefix': { S: 'GRANT#' },
        },
        ProjectionExpression: 'unitId',
      }));

      const unitIds = new Set<string>();
      for (const item of discovery.Items || []) {
        const unitId = item.unitId?.S;
        if (unitId) unitIds.add(unitId);
      }

      for (const unitId of unitIds) {
        // Harvest every pointer/guard partition this unit's rows name as the
        // UNIT# partition is read and deleted.
        const ledgerPks = new Set<string>();
        const unitsSecondaryPks = new Set<string>();
        const ledgerSecondaryPks = new Set<string>();

        let partition = await dynamodb.send(new QueryCommand({
          TableName: UNITS_TABLE,
          KeyConditionExpression: 'pk = :pk',
          ExpressionAttributeValues: {
            ':pk': { S: `UNIT#${unitId}` },
          },
        }));

        while (true) {
          const items = partition.Items || [];
          for (const item of items) {
            const itemPk = item.pk?.S;
            const itemSk = item.sk?.S;
            if (itemSk && itemSk.startsWith('UC#')) {
              if (!itemSk.includes('#MEMBER#')) {
                // Campaign row: the ledger partition it owns, plus the
                // join-code pointer partition it mints.
                ledgerPks.add(`UC#${unitId}#${itemSk.slice(3)}`);
                const joinCode = item.joinCode?.S;
                if (joinCode) unitsSecondaryPks.add(`JOIN#${joinCode}`);
              } else {
                // Membership row: the campaign-join guard partition and the
                // scout's commit partition.
                const campaignId = item.campaignId?.S;
                if (campaignId) unitsSecondaryPks.add(`CAMPAIGN_JOIN#${campaignId}`);
                const profileId = item.profileId?.S;
                if (profileId) ledgerSecondaryPks.add(`SCOUT_COMMIT#${profileId}`);
              }
            } else if (itemSk && itemSk.startsWith('INVITE#')) {
              // The invite row's sort key is its pointer partition's exact pk.
              unitsSecondaryPks.add(itemSk);
            }
            if (itemPk && itemSk) {
              try {
                await dynamodb.send(new DeleteItemCommand({
                  TableName: UNITS_TABLE,
                  Key: {
                    pk: { S: itemPk },
                    sk: { S: itemSk },
                  },
                }));
                deleted++;
              } catch (error) {
                console.error(`    Failed to delete unit row (${itemPk} / ${itemSk}):`, error);
              }
            }
          }
          const nextKey = partition.LastEvaluatedKey;
          if (!nextKey) break;
          partition = await dynamodb.send(new QueryCommand({
            TableName: UNITS_TABLE,
            KeyConditionExpression: 'pk = :pk',
            ExpressionAttributeValues: {
              ':pk': { S: `UNIT#${unitId}` },
            },
            ExclusiveStartKey: nextKey,
          }));
        }

        // Purge the ledger partitions this unit's campaigns wrote to,
        // harvesting the pointer partitions their rows name before those
        // rows are deleted.
        for (const ledgerPk of ledgerPks) {
          deleted += await purgePartition(UNIT_CAMPAIGN_LEDGER_TABLE, ledgerPk, (item) => {
            const itemSk = item.sk?.S;
            if (itemSk && itemSk.startsWith('EVENT#')) {
              const eventId = item.showAndSellId?.S;
              if (eventId) ledgerSecondaryPks.add(`EVENT_LOOKUP#${eventId}`);
            } else if (itemSk && itemSk.startsWith('WE_OWE#')) {
              const weOweId = item.weOweId?.S;
              if (weOweId) ledgerSecondaryPks.add(`WE_OWE_LOOKUP#${weOweId}`);
            } else if (itemSk && itemSk.startsWith('SIGNUP#')) {
              const profileId = item.profileId?.S;
              if (profileId) ledgerSecondaryPks.add(`SCOUT_COMMIT#${profileId}`);
            }
          });
        }

        // Sweep every secondary pointer/guard partition harvested for this
        // unit, on both tables.
        for (const pk of unitsSecondaryPks) {
          deleted += await purgePartition(UNITS_TABLE, pk);
        }
        for (const pk of ledgerSecondaryPks) {
          deleted += await purgePartition(UNIT_CAMPAIGN_LEDGER_TABLE, pk);
        }
      }
    }
  } catch (error) {
    if (isResourceNotFound(error)) {
      console.log(
        `  Units tables (${UNITS_TABLE} / ${UNIT_CAMPAIGN_LEDGER_TABLE}) do not exist on this stack, skipping units cleanup`,
      );
      return 0;
    }
    throw error;
  }

  return deleted;
}

export default async function globalTeardown(): Promise<void> {
  console.log('\n🧹 Running global test cleanup...');

  // Each cleanup stage runs independently: a failure in one stage is recorded
  // and the remaining stages still run, so partial cleanups are visible. A
  // composite error is thrown at the end if any stage failed.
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

  // Step 1: Get test account IDs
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
    // Step 2: Collect all profile IDs owned by test accounts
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

    // Step 3: Collect all campaign IDs from test user profiles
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

    // Step 4: Clean up in order of dependencies (child entities first)
    // NOTE: We delete SellerProfiles (Scouts) but NOT Account records or Cognito users
    counts.push(['Orders', await runStage('cleanupTestOrders', () => cleanupTestOrders(campaignIds))]);
    counts.push(['Invites', await runStage('cleanupTestInvites', () => cleanupTestInvites(profileIds, testAccountIds))]);
    counts.push(['Shares', await runStage('cleanupTestShares', () => cleanupTestShares(profileIds, testAccountIds))]);
    counts.push(['Campaigns', await runStage('cleanupTestCampaigns', () => cleanupTestCampaigns(profileIds))]);
    // Units and their ledger rows ride tables outside the profile-ownership graph.
    counts.push(['Units', await runStage('cleanupTestUnits', cleanupTestUnits)]);
    counts.push(['Catalogs', await runStage('cleanupTestCatalogs', cleanupTestCatalogs)]);
    counts.push(['SellerProfiles', await runStage('cleanupTestProfiles', cleanupTestProfiles)]);

    // Step 5: Clean up orphaned records (data integrity issues) - ONLY for test profiles
    console.log('\n  Cleaning up orphaned test data...');
    counts.push(['Orphaned Shares (test)', await runStage('cleanupOrphanedShares', () => cleanupOrphanedShares(profileIds))]);
    counts.push(['Orphaned Orders (test)', await runStage('cleanupOrphanedOrders', () => cleanupOrphanedOrders(profileIds))]);
    counts.push(['Orphaned Invites (test)', await runStage('cleanupOrphanedInvites', () => cleanupOrphanedInvites(profileIds))]);

    // Step 6: Clean up ALL orphaned shares and invites (DRY RUN by default)
    // Set DRY_RUN=false environment variable to actually delete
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
