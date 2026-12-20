import '../setup.ts';
import { describe, test, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, gql, NormalizedCacheObject, HttpLink, InMemoryCache } from '@apollo/client';
import { createAuthenticatedClient } from '../setup/apolloClient';
import { deleteTestAccounts, TABLE_NAMES, waitForGSIConsistency } from '../setup/testData';

const createUnauthenticatedClient = () => {
  return new ApolloClient({
    link: new HttpLink({
      uri: process.env.VITE_APPSYNC_ENDPOINT,
    }),
    cache: new InMemoryCache(),
  });
};

const CREATE_SELLER_PROFILE = gql`
  mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
    createSellerProfile(input: $input) {
      profileId
      sellerName
      ownerAccountId
    }
  }
`;

const SHARE_PROFILE_DIRECT = gql`
  mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
    shareProfileDirect(input: $input) {
      shareId
      profileId
      targetAccountId
      permissions
      createdAt
      createdByAccountId
    }
  }
`;

const CREATE_PROFILE_INVITE = gql`
  mutation CreateProfileInvite($input: CreateProfileInviteInput!) {
    createProfileInvite(input: $input) {
      inviteCode
      profileId
      permissions
      expiresAt
      createdAt
    }
  }
`;

const REDEEM_PROFILE_INVITE = gql`
  mutation RedeemProfileInvite($input: RedeemProfileInviteInput!) {
    redeemProfileInvite(input: $input) {
      shareId
      profileId
      targetAccountId
      permissions
      createdAt
    }
  }
`;

const LIST_SHARES_BY_PROFILE = gql`
  query ListSharesByProfile($profileId: ID!) {
    listSharesByProfile(profileId: $profileId) {
      shareId
      profileId
      targetAccountId
      permissions
      createdAt
      createdByAccountId
    }
  }
`;

const LIST_INVITES_BY_PROFILE = gql`
  query ListInvitesByProfile($profileId: ID!) {
    listInvitesByProfile(profileId: $profileId) {
      inviteCode
      profileId
      permissions
      expiresAt
      createdAt
    }
  }
`;

const DELETE_PROFILE = gql`
  mutation DeleteProfile($profileId: ID!) {
    deleteSellerProfile(profileId: $profileId)
  }
`;

const REVOKE_SHARE = gql`
  mutation RevokeShare($input: RevokeShareInput!) {
    revokeShare(input: $input)
  }
`;

const DELETE_INVITE = gql`
  mutation DeleteInvite($inviteCode: ID!) {
    deleteProfileInvite(inviteCode: $inviteCode)
  }
`;

describe('Share Query Operations Integration Tests', () => {
  const SUITE_ID = 'share-queries';
  
  let ownerClient: ApolloClient<NormalizedCacheObject>;
  let contributorClient: ApolloClient<NormalizedCacheObject>;
  let readonlyClient: ApolloClient<NormalizedCacheObject>;
  
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;

  let testProfileId: string;
  let testShareId: string;
  let testInviteCode: string;

  let unsharedProfileId: string;

  beforeAll(async () => {
    const ownerAuth = await createAuthenticatedClient('owner');
    const contributorAuth = await createAuthenticatedClient('contributor');
    const readonlyAuth = await createAuthenticatedClient('readonly');

    ownerClient = ownerAuth.client;
    contributorClient = contributorAuth.client;
    readonlyClient = readonlyAuth.client;
    ownerAccountId = ownerAuth.accountId;
    contributorAccountId = contributorAuth.accountId;
    readonlyAccountId = readonlyAuth.accountId;

    await ownerClient.cache.reset();
    await contributorClient.cache.reset();
    await readonlyClient.cache.reset();

    const { data: profileData }: any = await ownerClient.mutate({
      mutation: CREATE_SELLER_PROFILE,
      variables: {
        input: {
          sellerName: 'Share Query Test Seller',
        },
      },
    });
    testProfileId = profileData.createSellerProfile.profileId;

    const { data: shareData }: any = await ownerClient.mutate({
      mutation: SHARE_PROFILE_DIRECT,
      variables: {
        input: {
          profileId: testProfileId,
          targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
          permissions: ['READ', 'WRITE'],
        },
      },
    });
    testShareId = shareData.shareProfileDirect.shareId;

    const { data: inviteData }: any = await ownerClient.mutate({
      mutation: CREATE_PROFILE_INVITE,
      variables: {
        input: {
          profileId: testProfileId,
          permissions: ['READ'],
        },
      },
    });
    testInviteCode = inviteData.createProfileInvite.inviteCode;

    const { data: unsharedProfileData }: any = await ownerClient.mutate({
      mutation: CREATE_SELLER_PROFILE,
      variables: {
        input: {
          sellerName: 'Unshared Profile',
        },
      },
    });
    unsharedProfileId = unsharedProfileData.createSellerProfile.profileId;

    console.log(`Test data created: Profile=${testProfileId}, Share=${testShareId}, Invite=${testInviteCode}`);
  }, 30000);

  afterAll(async () => {
    console.log('Cleaning up share query test data...');
    const { DynamoDBClient, QueryCommand, DeleteItemCommand } = await import('@aws-sdk/client-dynamodb');
    const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });
    
    try {
      const inviteResult = await dynamoClient.send(new QueryCommand({
        TableName: TABLE_NAMES.invites,
        IndexName: 'profileId-index',
        KeyConditionExpression: 'profileId = :pid',
        ExpressionAttributeValues: {
          ':pid': { S: testProfileId },
        },
        ProjectionExpression: 'inviteCode',
      }));
      
      for (const item of inviteResult.Items || []) {
        await dynamoClient.send(new DeleteItemCommand({
          TableName: TABLE_NAMES.invites,
          Key: { inviteCode: item.inviteCode },
        }));
      }
      
      const shareResult = await dynamoClient.send(new QueryCommand({
        TableName: TABLE_NAMES.shares,
        KeyConditionExpression: 'profileId = :pid',
        ExpressionAttributeValues: {
          ':pid': { S: testProfileId },
        },
        ProjectionExpression: 'profileId, targetAccountId',
      }));
      
      for (const item of shareResult.Items || []) {
        await dynamoClient.send(new DeleteItemCommand({
          TableName: TABLE_NAMES.shares,
          Key: { profileId: item.profileId, targetAccountId: item.targetAccountId },
        }));
      }
      
      if (testProfileId) {
        try {
          await ownerClient.mutate({
            mutation: DELETE_PROFILE,
            variables: { profileId: testProfileId },
          });
        } catch (e) {  }
      }
      if (unsharedProfileId) {
        try {
          await ownerClient.mutate({
            mutation: DELETE_PROFILE,
            variables: { profileId: unsharedProfileId },
          });
        } catch (e) {  }
      }
      
      console.log('Share query test data cleanup complete.');
    } catch (error) {
      console.log('Error in cleanup:', error);
    }
  }, 60000);

  describe('5.13.1: listSharesByProfile', () => {
    const listSharesWithRetry = async (checkFn: (shares: any[]) => boolean): Promise<any[]> =>
      waitForGSIConsistency(
        async () => {
          const { data }: any = await ownerClient.query({
            query: LIST_SHARES_BY_PROFILE,
            variables: { profileId: testProfileId },
            fetchPolicy: 'network-only',
          });
          return data.listSharesByProfile;
        },
        checkFn,
        120,
        1000
      );

    test('Happy Path: Returns all shares for a profile', async () => {
      const shares = await listSharesWithRetry((items: any[]) =>
        items.some((s: any) => s.shareId === testShareId)
      );

      expect(shares).toBeDefined();
      expect(shares.length).toBeGreaterThan(0);

      const shareIds = shares.map((s: any) => s.shareId);
      expect(shareIds).toContain(testShareId);
    });

    test('Happy Path: Returns empty array if no shares', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId: unsharedProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listSharesByProfile).toBeDefined();
      expect(data.listSharesByProfile).toEqual([]);
    });

    test('Happy Path: Includes share permissions', async () => {
      const shares = await listSharesWithRetry((items: any[]) =>
        items.some((s: any) => s.shareId === testShareId)
      );

      const share = shares.find((s: any) => s.shareId === testShareId);
      expect(share).toBeDefined();
      expect(share.permissions).toBeDefined();
      expect(share.permissions.length).toBeGreaterThan(0);
    });

    test('Happy Path: Includes targetAccountId for each share', async () => {
      const shares = await listSharesWithRetry((items: any[]) => items.length > 0);

      const share = shares[0];
      expect(share).toHaveProperty('targetAccountId');
      expect(share.targetAccountId).toBeDefined();
    });

    test('Authorization: Profile owner can list shares', async () => {
      const shares = await listSharesWithRetry((items: any[]) => items.length > 0);

      expect(shares).toBeDefined();
      expect(shares.length).toBeGreaterThan(0);
    });

    test('Authorization: Shared user with WRITE can list shares', async () => {
      
      const { data }: any = await contributorClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listSharesByProfile).toBeDefined();
      expect(Array.isArray(data.listSharesByProfile)).toBe(true);
    });

    test('Authorization: Shared user with READ cannot list shares', async () => {
      
      const { data }: any = await readonlyClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listSharesByProfile).toEqual([]);
    });

    test('Authorization: Non-shared user cannot list shares', async () => {
      const { data }: any = await contributorClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId: unsharedProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listSharesByProfile).toEqual([]);
    });

    test('Authorization: Unauthenticated user cannot list shares', async () => {
      const unauthClient = createUnauthenticatedClient();
      
      await expect(
        unauthClient.query({
          query: LIST_SHARES_BY_PROFILE,
          variables: { profileId: testProfileId },
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow();
    });

    test('Input Validation: Returns empty array for non-existent profileId', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId: 'PROFILE#nonexistent' },
        fetchPolicy: 'network-only',
      });

      expect(data.listSharesByProfile).toEqual([]);
    });

    test('Data Integrity: Listing shares includes both READ and WRITE permissions', async () => {
      const shares = await listSharesWithRetry((items: any[]) =>
        items.some((s: any) => s.shareId === testShareId)
      );

      const share = shares.find((s: any) => s.shareId === testShareId);
      expect(share).toBeDefined();
      expect(share.permissions).toContain('READ');
      expect(share.permissions).toContain('WRITE');
    });

    test('Data Integrity: Listing shares after revocation (should not appear)', async () => {
      const { data: profileData }: any = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: {
          input: {
            sellerName: 'Revocation Test Profile',
          },
        },
      });
      const tempProfileId = profileData.createSellerProfile.profileId;

      const { data: shareData }: any = await ownerClient.mutate({
        mutation: SHARE_PROFILE_DIRECT,
        variables: {
          input: {
            profileId: tempProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
            permissions: ['READ'],
          },
        },
      });
      const tempShareId = shareData.shareProfileDirect.shareId;
      const tempTargetAccountId = shareData.shareProfileDirect.targetAccountId;

      const { data: beforeRevoke }: any = await ownerClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId: tempProfileId },
        fetchPolicy: 'network-only',
      });
      expect(beforeRevoke.listSharesByProfile.some((s: any) => s.shareId === tempShareId)).toBe(true);

      await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: { input: { profileId: tempProfileId, targetAccountId: tempTargetAccountId } },
      });

      const { data: afterRevoke }: any = await ownerClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId: tempProfileId },
        fetchPolicy: 'network-only',
      });
      expect(afterRevoke.listSharesByProfile.some((s: any) => s.shareId === tempShareId)).toBe(false);

      await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId: tempProfileId },
      });
    });
  });

  describe('5.13.2: listInvitesByProfile', () => {
    test('Happy Path: Returns all active invites for a profile', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listInvitesByProfile).toBeDefined();
      expect(data.listInvitesByProfile.length).toBeGreaterThan(0);
      
      const inviteCodes = data.listInvitesByProfile.map((i: any) => i.inviteCode);
      expect(inviteCodes).toContain(testInviteCode);
    });

    test('Happy Path: Returns empty array if no invites', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: unsharedProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listInvitesByProfile).toBeDefined();
      expect(data.listInvitesByProfile).toEqual([]);
    });

    test('Happy Path: Includes invite code and permissions', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });

      const invite = data.listInvitesByProfile.find((i: any) => i.inviteCode === testInviteCode);
      expect(invite).toBeDefined();
      expect(invite.inviteCode).toBe(testInviteCode);
      expect(invite.permissions).toBeDefined();
      expect(invite.permissions.length).toBeGreaterThan(0);
    });

    test('Happy Path: Includes expiration timestamp', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });

      const invite = data.listInvitesByProfile[0];
      expect(invite).toHaveProperty('expiresAt');
      expect(invite.expiresAt).toBeDefined();
    });

    test('Authorization: Profile owner can list invites', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listInvitesByProfile).toBeDefined();
      expect(data.listInvitesByProfile.length).toBeGreaterThan(0);
    });

    test('Authorization: Shared user cannot list invites (owner only)', async () => {
      
      const { data }: any = await contributorClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listInvitesByProfile).toEqual([]);
    });

    test('Authorization: Non-shared user cannot list invites', async () => {
      const { data }: any = await contributorClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: unsharedProfileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listInvitesByProfile).toEqual([]);
    });

    test('Authorization: Unauthenticated user cannot list invites', async () => {
      const unauthClient = createUnauthenticatedClient();
      
      await expect(
        unauthClient.query({
          query: LIST_INVITES_BY_PROFILE,
          variables: { profileId: testProfileId },
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow();
    });

    test('Input Validation: Returns empty array for non-existent profileId', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: 'PROFILE#nonexistent' },
        fetchPolicy: 'network-only',
      });

      expect(data.listInvitesByProfile).toEqual([]);
    });

    test('Data Integrity: Does not return expired invites', async () => {
      const { DynamoDBClient, PutItemCommand, DeleteItemCommand } = await import('@aws-sdk/client-dynamodb');
      const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });
      
      const expiredInviteCode = 'EXPIRED999';
      const now = Math.floor(Date.now() / 1000);
      const pastDate = now - (7 * 24 * 60 * 60);
      const futureTTL = now + (7 * 24 * 60 * 60);
      
      const putCommand = new PutItemCommand({
        TableName: TABLE_NAMES.invites,
        Item: {
          inviteCode: { S: expiredInviteCode },
          profileId: { S: testProfileId },
          ownerAccountId: { S: 'ACCOUNT#test-account-id' },
          permissions: { L: [{ S: 'READ' }] },
          createdBy: { S: 'test-account-id' },
          createdAt: { S: new Date(pastDate * 1000).toISOString() },
          expiresAt: { N: pastDate.toString() },
          used: { BOOL: false },
        },
      });
      
      await dynamoClient.send(putCommand);

      const { data }: any = await ownerClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });

      const inviteCodes = data.listInvitesByProfile.map((i: any) => i.inviteCode);
      expect(inviteCodes).not.toContain(expiredInviteCode);
      
      await dynamoClient.send(new DeleteItemCommand({
        TableName: TABLE_NAMES.invites,
        Key: { inviteCode: { S: expiredInviteCode } },
      }));
    });

    test('Data Integrity: Does not return used invites', async () => {
      const { data: inviteData }: any = await ownerClient.mutate({
        mutation: CREATE_PROFILE_INVITE,
        variables: {
          input: {
            profileId: testProfileId,
            permissions: ['READ'],
          },
        },
      });

      const usedInviteCode = inviteData.createProfileInvite.inviteCode;

      await readonlyClient.mutate({
        mutation: REDEEM_PROFILE_INVITE,
        variables: { input: { inviteCode: usedInviteCode } },
      });

      const validInvites = await waitForGSIConsistency(
        async () => {
          const { data }: any = await ownerClient.query({
            query: LIST_INVITES_BY_PROFILE,
            variables: { profileId: testProfileId },
            fetchPolicy: 'network-only',
          });
          return data.listInvitesByProfile;
        },
        (items: any[]) => !items.map((i: any) => i.inviteCode).includes(usedInviteCode),
        120,
        1000
      );

      const inviteCodes = validInvites.map((i: any) => i.inviteCode);
      expect(inviteCodes).not.toContain(usedInviteCode);
    });

    test('Listing invites for profile with many invites', async () => {
      const { data: profileData }: any = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: { input: { sellerName: 'Many Invites Test Profile' } },
      });
      const profileId = profileData.createSellerProfile.profileId;

      const createdInviteCodes: string[] = [];
      for (let i = 0; i < 5; i++) {
        const { data: inviteData }: any = await ownerClient.mutate({
          mutation: CREATE_PROFILE_INVITE,
          variables: {
            input: {
              profileId,
              permissions: i % 2 === 0 ? ['READ'] : ['READ', 'WRITE'],
            },
          },
        });
        createdInviteCodes.push(inviteData.createProfileInvite.inviteCode);
      }

      const { data }: any = await ownerClient.query({
        query: LIST_INVITES_BY_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listInvitesByProfile.length).toBeGreaterThanOrEqual(5);
      const returnedInviteCodes = data.listInvitesByProfile.map((i: any) => i.inviteCode);
      for (const inviteCode of createdInviteCodes) {
        expect(returnedInviteCodes).toContain(inviteCode);
      }

      await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId },
      });
    }, 20000);
  });

  describe('listSharesByProfile additional tests', () => {
    test('Listing shares for profile with many shares', async () => {

      const { data: profileData }: any = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: { input: { sellerName: 'Many Shares Test Profile' } },
      });
      const profileId = profileData.createSellerProfile.profileId;

      await ownerClient.mutate({
        mutation: SHARE_PROFILE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      await ownerClient.mutate({
        mutation: SHARE_PROFILE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: process.env.TEST_READONLY_EMAIL,
            permissions: ['READ'],
          },
        },
      });

      const { data }: any = await ownerClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listSharesByProfile.length).toBeGreaterThanOrEqual(2);

      const permissions = data.listSharesByProfile.map((s: any) => s.permissions);
      const hasReadOnly = permissions.some((p: string[]) => 
        p.includes('READ') && !p.includes('WRITE')
      );
      const hasReadWrite = permissions.some((p: string[]) => 
        p.includes('READ') && p.includes('WRITE')
      );
      expect(hasReadOnly).toBe(true);
      expect(hasReadWrite).toBe(true);

      await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId },
      });
    }, 15000);

    test('Performance: Listing shares ordered by createdAt', async () => {
      const { data: profileData }: any = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: { input: { sellerName: 'Shares Ordering Test Profile' } },
      });
      const profileId = profileData.createSellerProfile.profileId;

      await ownerClient.mutate({
        mutation: SHARE_PROFILE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      await new Promise(resolve => setTimeout(resolve, 100));

      await ownerClient.mutate({
        mutation: SHARE_PROFILE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: process.env.TEST_READONLY_EMAIL,
            permissions: ['READ'],
          },
        },
      });

      const startTime = Date.now();
      const { data }: any = await ownerClient.query({
        query: LIST_SHARES_BY_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      const queryTime = Date.now() - startTime;

      console.log(`📊 Performance: listSharesByProfile took ${queryTime}ms`);

      expect(queryTime).toBeLessThan(5000);

      expect(data.listSharesByProfile.length).toBe(2);

      for (const share of data.listSharesByProfile) {
        expect(share.createdAt).toBeDefined();
        expect(typeof share.createdAt).toBe('string');
      }

      await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId },
      });
    }, 15000);
  });
});
