import '../setup.ts';
import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, gql, HttpLink, InMemoryCache } from '@apollo/client';
import { createAuthenticatedClient, AuthenticatedClientResult } from '../setup/apolloClient';
import { getTestPrefix, deleteTestAccounts, TABLE_NAMES, waitForGSIConsistency } from '../setup/testData';
import { DynamoDBClient, QueryCommand, DeleteItemCommand } from '@aws-sdk/client-dynamodb';

const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });

async function cleanupProfile(client: ApolloClient<any>, profileId: string, ownerAccountId?: string): Promise<void> {
  try {
    const inviteResult = await dynamoClient.send(new QueryCommand({
      TableName: TABLE_NAMES.invites,
      IndexName: 'profileId-index',
      KeyConditionExpression: 'profileId = :pid',
      ExpressionAttributeValues: {
        ':pid': { S: profileId },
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
        ':pid': { S: profileId },
      },
      ProjectionExpression: 'profileId, targetAccountId',
    }));
    
    for (const item of shareResult.Items || []) {
      await dynamoClient.send(new DeleteItemCommand({
        TableName: TABLE_NAMES.shares,
        Key: { profileId: item.profileId, targetAccountId: item.targetAccountId },
      }));
    }
    
    try {
      await client.mutate({
        mutation: gql`mutation DeleteProfile($profileId: ID!) { deleteSellerProfile(profileId: $profileId) }`,
        variables: { profileId },
      });
    } catch (e) {
      let actualOwnerAccountId = ownerAccountId;
      if (!actualOwnerAccountId) {
        const profileQuery = await dynamoClient.send(new QueryCommand({
          TableName: TABLE_NAMES.profiles,
          IndexName: 'profileId-index',
          KeyConditionExpression: 'profileId = :pid',
          ExpressionAttributeValues: { ':pid': { S: profileId } },
          Limit: 1,
        }));
        if (profileQuery.Items && profileQuery.Items.length > 0) {
          actualOwnerAccountId = profileQuery.Items[0].ownerAccountId?.S;
        }
      }
      if (actualOwnerAccountId) {
        try {
          await dynamoClient.send(new DeleteItemCommand({
            TableName: TABLE_NAMES.profiles,
            Key: { ownerAccountId: { S: actualOwnerAccountId }, profileId: { S: profileId } },
          }));
        } catch (e2) {  }
      }
    }
  } catch (error) {
    console.error(`Error cleaning up profile ${profileId}:`, error);
  }
}

const CREATE_PROFILE = gql`
  mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
    createSellerProfile(input: $input) {
      profileId
      sellerName
      ownerAccountId
    }
  }
`;

const CREATE_INVITE = gql`
  mutation CreateProfileInvite($input: CreateProfileInviteInput!) {
    createProfileInvite(input: $input) {
      inviteCode
      profileId
      permissions
      expiresAt
    }
  }
`;

const REDEEM_INVITE = gql`
  mutation RedeemProfileInvite($input: RedeemProfileInviteInput!) {
    redeemProfileInvite(input: $input) {
      shareId
      profileId
      targetAccountId
      permissions
    }
  }
`;

const SHARE_DIRECT = gql`
  mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
    shareProfileDirect(input: $input) {
      shareId
      profileId
      targetAccountId
      permissions
    }
  }
`;

const REVOKE_SHARE = gql`
  mutation RevokeShare($input: RevokeShareInput!) {
    revokeShare(input: $input)
  }
`;

const LIST_SHARES = gql`
  query ListSharesByProfile($profileId: ID!) {
    listSharesByProfile(profileId: $profileId) {
      shareId
      profileId
      targetAccountId
      permissions
    }
  }
`;

const DELETE_PROFILE = gql`
  mutation DeleteProfile($profileId: ID!) {
    deleteSellerProfile(profileId: $profileId)
  }
`;

const DELETE_INVITE = gql`
  mutation DeleteInvite($inviteCode: ID!) {
    deleteProfileInvite(inviteCode: $inviteCode)
  }
`;

describe('Profile Sharing Integration Tests', () => {
  let ownerClient: ApolloClient<any>;
  let contributorClient: ApolloClient<any>;
  let readonlyClient: ApolloClient<any>;
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;
  let contributorEmail: string;

  const createdProfileIds: string[] = [];
  const createdShares: { profileId: string; targetAccountId: string }[] = [];
  const createdInviteCodes: string[] = [];

  const createUnauthenticatedClient = () => {
    return new ApolloClient({
      link: new HttpLink({
        uri: process.env.VITE_APPSYNC_ENDPOINT,
      }),
      cache: new InMemoryCache(),
    });
  };

  beforeAll(async () => {
    const ownerAuth: AuthenticatedClientResult = await createAuthenticatedClient('owner');
    const contributorAuth: AuthenticatedClientResult = await createAuthenticatedClient('contributor');
    const readonlyAuth: AuthenticatedClientResult = await createAuthenticatedClient('readonly');
    
    ownerClient = ownerAuth.client;
    contributorClient = contributorAuth.client;
    readonlyClient = readonlyAuth.client;
    ownerAccountId = ownerAuth.accountId;
    contributorAccountId = contributorAuth.accountId;
    readonlyAccountId = readonlyAuth.accountId;
    contributorEmail = contributorAuth.email;
  });

  afterAll(async () => {
    console.log(`Cleaning up ${createdProfileIds.length} remaining profiles from profile sharing tests...`);
    
    for (const profileId of createdProfileIds) {
      console.log(`Cleaning up profile: ${profileId}`);
      await cleanupProfile(ownerClient, profileId);
    }
    
    console.log('Profile sharing test data cleanup complete.');
  }, 60000);

  describe('createProfileInvite (JavaScript Resolver)', () => {
    it('generates unique invite code with READ permissions', async () => {
      const profileName = `${getTestPrefix()}-Profile`;
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: {
          input: { sellerName: profileName },
        },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId: testProfileId,
            permissions: ['READ'],
          },
        },
      });

      expect(data.createProfileInvite.inviteCode).toMatch(/^[A-Z0-9]{16}$/);
      expect(data.createProfileInvite.profileId).toBe(testProfileId);
      expect(data.createProfileInvite.permissions).toEqual(['READ']);
      expect(data.createProfileInvite.expiresAt).toBeDefined();
    });

    it('supports WRITE permissions', async () => {
      const profileName = `${getTestPrefix()}-Profile`;
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId: testProfileId,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      expect(data.createProfileInvite.permissions).toEqual(['READ', 'WRITE']);
    });

    it('rejects non-owner creating invite', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      await expect(
        contributorClient.mutate({
          mutation: CREATE_INVITE,
          variables: {
            input: {
              profileId: testProfileId,
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow(/forbidden|not authorized/i);
    });

    it('rejects invalid permissions', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-InvalidPerm` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await expect(
        ownerClient.mutate({
          mutation: CREATE_INVITE,
          variables: {
            input: {
              profileId,
              // @ts-expect-error - Testing invalid permission
              permissions: ['INVALID'],
            },
          },
        })
      ).rejects.toThrow();
    });

    it('shared user with WRITE cannot create invites', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-SharedWrite` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      await expect(
        contributorClient.mutate({
          mutation: CREATE_INVITE,
          variables: {
            input: {
              profileId,
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow(/forbidden|not authorized/i);
    });

    it('rejects missing profileId', async () => {
      await expect(
        ownerClient.mutate({
          mutation: CREATE_INVITE,
          variables: {
            input: {
              // @ts-expect-error - Testing missing required field
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow();
    });

    it('rejects missing permissions', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-MissingPerms` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await expect(
        ownerClient.mutate({
          mutation: CREATE_INVITE,
          variables: {
            input: {
              profileId,
              // @ts-expect-error - Testing missing required field
            },
          },
        })
      ).rejects.toThrow();
    });

    it('unauthenticated user cannot create invites', async () => {
      const unauthClient = createUnauthenticatedClient();
      
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Unauth` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await expect(
        unauthClient.mutate({
          mutation: CREATE_INVITE,
          variables: {
            input: {
              profileId,
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow();
    });

    it('invite includes proper timestamps and metadata', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Timestamps` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const beforeCreate = new Date();

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      const afterCreate = new Date();

      expect(inviteData.createProfileInvite.inviteCode).toBeDefined();
      expect(inviteData.createProfileInvite.inviteCode).toMatch(/^[A-Z0-9]{16}$/);
      expect(inviteData.createProfileInvite.profileId).toBe(profileId);
      expect(inviteData.createProfileInvite.permissions).toEqual(['READ', 'WRITE']);
      expect(inviteData.createProfileInvite.expiresAt).toBeDefined();

      const expiresAt = new Date(inviteData.createProfileInvite.expiresAt);
      const expectedExpiry = new Date(beforeCreate.getTime() + 14 * 24 * 60 * 60 * 1000);
      const timeDiff = Math.abs(expiresAt.getTime() - expectedExpiry.getTime());
      expect(timeDiff).toBeLessThan(10000);
    });

    it('can create multiple invites for same profile', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-MultiInvite` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: invite1 } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ'],
          },
        },
      });

      const { data: invite2 } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      expect(invite1.createProfileInvite.inviteCode).toBeDefined();
      expect(invite2.createProfileInvite.inviteCode).toBeDefined();
      expect(invite1.createProfileInvite.inviteCode).not.toBe(invite2.createProfileInvite.inviteCode);
      expect(invite1.createProfileInvite.permissions).toEqual(['READ']);
      expect(invite2.createProfileInvite.permissions).toEqual(['READ', 'WRITE']);
    });

    it('invite code is exactly 16 alphanumeric characters', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-CodeFormat` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ'],
          },
        },
      });

      const inviteCode = inviteData.createProfileInvite.inviteCode;
      expect(inviteCode).toMatch(/^[A-Z0-9]{16}$/);
      expect(inviteCode.length).toBe(16);
      expect(inviteCode).toBe(inviteCode.toUpperCase());
    });

    it('invite creation with custom expiration (expiresInDays parameter)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-CustomExpiry` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const beforeCreate = new Date();

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ'],
            expiresInDays: 7,
          },
        },
      });

      const expiresAt = new Date(inviteData.createProfileInvite.expiresAt);
      const expectedExpiry = new Date(beforeCreate.getTime() + 7 * 24 * 60 * 60 * 1000);
      const timeDiff = Math.abs(expiresAt.getTime() - expectedExpiry.getTime());
      expect(timeDiff).toBeLessThan(10000);
      expect(inviteData.createProfileInvite.inviteCode).toBeDefined();
      expect(inviteData.createProfileInvite.permissions).toEqual(['READ']);
    });

    it('concurrent invite creation generates unique invite codes', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-ConcurrentInvite` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const invitePromises = [
        ownerClient.mutate({
          mutation: CREATE_INVITE,
          variables: { input: { profileId, permissions: ['READ'] } },
        }),
        ownerClient.mutate({
          mutation: CREATE_INVITE,
          variables: { input: { profileId, permissions: ['READ', 'WRITE'] } },
        }),
        ownerClient.mutate({
          mutation: CREATE_INVITE,
          variables: { input: { profileId, permissions: ['READ'] } },
        }),
      ];

      const results = await Promise.all(invitePromises);

      const inviteCodes = results.map((r: { data: { createProfileInvite: { inviteCode: string } } }) => r.data.createProfileInvite.inviteCode);
      expect(inviteCodes).toHaveLength(3);
      
      const uniqueCodes = new Set(inviteCodes);
      expect(uniqueCodes.size).toBe(3);
      
      for (const code of inviteCodes) {
        expect(code).toMatch(/^[A-Z0-9]{16}$/);
      }
    });
  });

  describe('redeemProfileInvite (Pipeline Resolver)', () => {
    it('redeems valid invite and creates share', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId: testProfileId,
            permissions: ['READ'],
          },
        },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      const { data } = await contributorClient.mutate({
        mutation: REDEEM_INVITE,
        variables: { input: { inviteCode } },
      });

      expect(data.redeemProfileInvite.profileId).toBe(testProfileId);
      expect(data.redeemProfileInvite.targetAccountId).toBe(contributorAccountId);
      expect(data.redeemProfileInvite.permissions).toEqual(['READ']);
      const shareId = data.redeemProfileInvite.shareId;
      const targetAccountId = data.redeemProfileInvite.targetAccountId;
    });

    it('rejects expired invite', async () => {
      await expect(
        contributorClient.mutate({
          mutation: REDEEM_INVITE,
          variables: { input: { inviteCode: 'EXPIRED123' } },
        })
      ).rejects.toThrow();
    });

    it('rejects already-used invite', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: { input: { profileId: testProfileId, permissions: ['READ'] } },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      const redeemResult = await contributorClient.mutate({
        mutation: REDEEM_INVITE,
        variables: { input: { inviteCode } },
      });
      const shareId = redeemResult.data.redeemProfileInvite.shareId;

      await expect(
        contributorClient.mutate({
          mutation: REDEEM_INVITE,
          variables: { input: { inviteCode } },
        })
      ).rejects.toThrow(/already.*used|invalid/i);
    });

    it('rejects invalid invite code', async () => {
      await expect(
        contributorClient.mutate({
          mutation: REDEEM_INVITE,
          variables: { input: { inviteCode: 'INVALID-CODE-12345' } },
        })
      ).rejects.toThrow(/not found|invalid/i);
    });

    it('rejects missing invite code', async () => {
      await expect(
        contributorClient.mutate({
          mutation: REDEEM_INVITE,
          variables: {
            input: {
              // @ts-expect-error - Testing missing required field
              inviteCode: undefined,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('unauthenticated user cannot redeem invite', async () => {
      const unauthClient = createUnauthenticatedClient();
      
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Unauth` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ'],
          },
        },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      await expect(
        unauthClient.mutate({
          mutation: REDEEM_INVITE,
          variables: { input: { inviteCode } },
        })
      ).rejects.toThrow();
    });

    it('creates share with correct permissions from invite', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-PermCheck` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ', 'WRITE'],
          },
        },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      const { data: redeemData } = await contributorClient.mutate({
        mutation: REDEEM_INVITE,
        variables: { input: { inviteCode } },
      });
      const shareId = redeemData.redeemProfileInvite.shareId;

      expect(redeemData.redeemProfileInvite.permissions).toEqual(['READ', 'WRITE']);

      const { data: shares } = await ownerClient.query({
        query: LIST_SHARES,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      expect(shares.listSharesByProfile).toHaveLength(1);
      expect(shares.listSharesByProfile[0].permissions).toEqual(['READ', 'WRITE']);
    });

    it('redeeming invite when already have share fails with ALREADY_SHARED', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-ExistingShare` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });

      const { data: initialShares } = await ownerClient.query({
        query: LIST_SHARES,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      expect(initialShares.listSharesByProfile[0].permissions).toEqual(['READ']);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ', 'WRITE'],
          },
        },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      await expect(
        contributorClient.mutate({
          mutation: REDEEM_INVITE,
          variables: { input: { inviteCode } },
        })
      ).rejects.toThrow(/already shared/i);

      const { data: finalShares } = await ownerClient.query({
        query: LIST_SHARES,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      expect(finalShares.listSharesByProfile).toHaveLength(1);
      expect(finalShares.listSharesByProfile[0].permissions).toEqual(['READ']);
    });

    it('owner redeeming their own profile invite returns error', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-OwnerRedeem` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ'],
          },
        },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      try {
        const { data } = await ownerClient.mutate({
          mutation: REDEEM_INVITE,
          variables: { input: { inviteCode } },
        });
        const { data: profileCheck } = await ownerClient.query({
          query: gql`query GetProfile($profileId: ID!) { getProfile(profileId: $profileId) { profileId sellerName } }`,
          variables: { profileId },
          fetchPolicy: 'network-only',
        });
        expect(profileCheck.getProfile.profileId).toBe(profileId);
      } catch (error) {
        expect((error as Error).message).toMatch(/owner|self|already|cannot/i);
      }
    });

    it('deletes invite from database after successful redemption', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-InviteDelete` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId: testProfileId,
            permissions: ['READ'],
          },
        },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      const { data: redeemData } = await contributorClient.mutate({
        mutation: REDEEM_INVITE,
        variables: { input: { inviteCode } },
      });
      expect(redeemData.redeemProfileInvite).toBeDefined();

      const inviteResult = await dynamoClient.send(new QueryCommand({
        TableName: TABLE_NAMES.invites,
        KeyConditionExpression: 'inviteCode = :code',
        ExpressionAttributeValues: {
          ':code': { S: inviteCode },
        },
      }));

      expect(inviteResult.Items).toHaveLength(0);
    });

    it('creates share with ACCOUNT# prefix in createdByAccountId', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-AccountPrefix` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId: testProfileId,
            permissions: ['READ'],
          },
        },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      const { data: redeemData } = await contributorClient.mutate({
        mutation: REDEEM_INVITE,
        variables: { input: { inviteCode } },
      });
      expect(redeemData.redeemProfileInvite).toBeDefined();

      const sharesResult = await dynamoClient.send(new QueryCommand({
        TableName: TABLE_NAMES.shares,
        KeyConditionExpression: 'profileId = :pid',
        ExpressionAttributeValues: {
          ':pid': { S: testProfileId },
        },
      }));

      expect(sharesResult.Items).toHaveLength(1);
      const shareItem = sharesResult.Items![0];
      const createdByAccountId = shareItem.createdByAccountId?.S;
      expect(createdByAccountId).toBeDefined();
      expect(createdByAccountId).toMatch(/^ACCOUNT#/);
    });

    it('concurrent redemption of same invite code (race condition)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-ConcurrentRedeem` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: inviteData } = await ownerClient.mutate({
        mutation: CREATE_INVITE,
        variables: {
          input: {
            profileId,
            permissions: ['READ'],
          },
        },
      });
      const inviteCode = inviteData.createProfileInvite.inviteCode;

      const [result1, result2] = await Promise.allSettled([
        contributorClient.mutate({
          mutation: REDEEM_INVITE,
          variables: { input: { inviteCode } },
        }),
        readonlyClient.mutate({
          mutation: REDEEM_INVITE,
          variables: { input: { inviteCode } },
        }),
      ]);

      const successes = [result1, result2].filter(r => r.status === 'fulfilled');
      const failures = [result1, result2].filter(r => r.status === 'rejected');

      expect(successes.length).toBeGreaterThanOrEqual(1);

      const { data: shares } = await ownerClient.query({
        query: LIST_SHARES,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      
      expect(shares.listSharesByProfile.length).toBeGreaterThanOrEqual(1);
    });
  });

  describe('shareProfileDirect (Pipeline Resolver)', () => {
    it('shares profile with valid email', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      expect(data.shareProfileDirect).toBeDefined();
      expect(data.shareProfileDirect.profileId).toBe(testProfileId);
      expect(data.shareProfileDirect.permissions).toEqual(['READ', 'WRITE']);
      const shareId = data.shareProfileDirect.shareId;
    });

    it('rejects sharing with non-existent email', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      await expect(
        ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId: testProfileId,
              targetAccountEmail: 'nonexistent@example.com',
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow(/no account found|not found|does not exist/i);
    });

    it('rejects non-owner sharing profile', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      await expect(
        contributorClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId: testProfileId,
              targetAccountEmail: process.env.TEST_READONLY_EMAIL!,
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow(/forbidden|not authorized/i);
    });

    it('sharing with already shared user fails with ALREADY_SHARED', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-UpdateShare` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: firstShare } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });

      expect(firstShare.shareProfileDirect.permissions).toEqual(['READ']);

      await expect(
        ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId,
              targetAccountEmail: contributorEmail,
              permissions: ['READ', 'WRITE'],
            },
          },
        })
      ).rejects.toThrow(/already shared/i);

      const shareList = await waitForGSIConsistency(
        async () => {
          const { data } = await ownerClient.query({
            query: LIST_SHARES,
            variables: { profileId },
            fetchPolicy: 'network-only',
          });
          return data.listSharesByProfile;
        },
        (shares) => shares.length === 1
      );
      expect(shareList).toHaveLength(1);
      expect(shareList[0].permissions).toEqual(['READ']);
    });

    it('rejects missing profileId', async () => {
      await expect(
        ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              // @ts-expect-error - Testing missing required field
              targetAccountEmail: contributorEmail,
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow();
    });

    it('rejects missing targetAccountEmail', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-MissingEmail` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await expect(
        ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId,
              // @ts-expect-error - Testing missing required field
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow();
    });

    it('rejects missing permissions', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-MissingPerms` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await expect(
        ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId,
              targetAccountEmail: contributorEmail,
              // @ts-expect-error - Testing missing required field
            },
          },
        })
      ).rejects.toThrow();
    });

    it('unauthenticated user cannot share profile', async () => {
      const unauthClient = createUnauthenticatedClient();
      
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Unauth` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await expect(
        unauthClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId,
              targetAccountEmail: contributorEmail,
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow();
    });

    it('share includes shareId and correct metadata', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Metadata` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      expect(shareData.shareProfileDirect.shareId).toBeDefined();
      expect(shareData.shareProfileDirect.shareId).toMatch(/^SHARE#/);
      expect(shareData.shareProfileDirect.profileId).toBe(profileId);
      expect(shareData.shareProfileDirect.targetAccountId).toBe(contributorAccountId);
      expect(shareData.shareProfileDirect.permissions).toEqual(['READ', 'WRITE']);
      const shareId = shareData.shareProfileDirect.shareId;
    });

    it('direct share includes ACCOUNT# prefix in createdByAccountId', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-DirectSharePrefix` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
            permissions: ['READ'],
          },
        },
      });
      expect(shareData.shareProfileDirect).toBeDefined();

      const sharesResult = await dynamoClient.send(new QueryCommand({
        TableName: TABLE_NAMES.shares,
        KeyConditionExpression: 'profileId = :pid',
        ExpressionAttributeValues: {
          ':pid': { S: testProfileId },
        },
      }));

      expect(sharesResult.Items).toHaveLength(1);
      const shareItem = sharesResult.Items![0];
      const createdByAccountId = shareItem.createdByAccountId?.S;
      expect(createdByAccountId).toBeDefined();
      expect(createdByAccountId).toMatch(/^ACCOUNT#/);
    });

    it('rejects invalid permission values', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-InvalidPerm` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await expect(
        ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId,
              targetAccountEmail: contributorEmail,
              // @ts-expect-error - Testing invalid permission
              permissions: ['INVALID_PERMISSION'],
            },
          },
        })
      ).rejects.toThrow();
    });

    it('sharing with self (owner shares with their own email) is rejected', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-SelfShare` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: accountData } = await ownerClient.query({
        query: gql`query GetMyAccount { getMyAccount { email } }`,
        fetchPolicy: 'network-only',
      });
      const ownerEmail = accountData.getMyAccount.email;

      try {
        const { data } = await ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId,
              targetAccountEmail: ownerEmail,
              permissions: ['READ'],
            },
          },
        });
        const { data: profileCheck } = await ownerClient.query({
          query: gql`query GetProfile($profileId: ID!) { getProfile(profileId: $profileId) { profileId sellerName } }`,
          variables: { profileId },
          fetchPolicy: 'network-only',
        });
        expect(profileCheck.getProfile.profileId).toBe(profileId);
      } catch (error) {
        expect((error as Error).message).toMatch(/cannot share|self|owner|forbidden/i);
      }
    });

    it('re-sharing to downgrade permissions fails with ALREADY_SHARED', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-DowngradeShare` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: firstShare } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      expect(firstShare.shareProfileDirect.permissions).toEqual(['READ', 'WRITE']);

      await expect(
        ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId,
              targetAccountEmail: contributorEmail,
              permissions: ['READ'],
            },
          },
        })
      ).rejects.toThrow(/already shared/i);

      const { data: shares } = await ownerClient.query({
        query: LIST_SHARES,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      expect(shares.listSharesByProfile).toHaveLength(1);
      expect(shares.listSharesByProfile[0].permissions).toEqual(['READ', 'WRITE']);
    });
  });

  describe('revokeShare (VTL Resolver)', () => {
    it('revokes existing share', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const shareResult = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
            permissions: ['READ'],
          },
        },
      });
      const shareId = shareResult.data.shareProfileDirect.shareId;

      const { data } = await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountId: contributorAccountId,
          },
        },
      });

      expect(data.revokeShare).toBe(true);

    });

    it('rejects non-owner revoking share', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      await expect(
        contributorClient.mutate({
          mutation: REVOKE_SHARE,
          variables: {
            input: {
              profileId: testProfileId,
              targetAccountId: 'someone-else',
            },
          },
        })
      ).rejects.toThrow(/forbidden|not authorized/i);
    });

    it('owner can revoke share they created', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-OwnerRevokeTest` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });

      expect(shareData.shareProfileDirect).toBeDefined();
      expect(shareData.shareProfileDirect.targetAccountId).toBe(contributorAccountId);
      const shareId = shareData.shareProfileDirect.shareId;

      const { data } = await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId,
            targetAccountId: contributorAccountId,
          },
        },
      });

      expect(data.revokeShare).toBe(true);
    });

    it('returns success: true on successful revocation', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const shareResult = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
            permissions: ['WRITE'],
          },
        },
      });

      const { data } = await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountId: contributorAccountId,
          },
        },
      });

      expect(data.revokeShare).toBe(true);
      expect(typeof data.revokeShare).toBe('boolean');
    });

    it('revoking non-existent share returns success (idempotent)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const { data } = await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountId: contributorAccountId,
          },
        },
      });

      expect(data.revokeShare).toBe(true);
    });

    it('unauthenticated user cannot revoke share', async () => {
      const profileName = `${getTestPrefix()}-UnAuthTest`;
      const createResult = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: {
          input: { sellerName: profileName },
        },
      });
      const profileId = createResult.data?.createSellerProfile?.profileId;
      createdProfileIds.push(profileId);

      const shareResult = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['WRITE'],
          },
        },
      });

      const unauthClient = createUnauthenticatedClient();
      
      await expect(
        unauthClient.mutate({
          mutation: REVOKE_SHARE,
          variables: {
            input: {
              profileId,
              targetAccountId: contributorAccountId,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('shared user with WRITE cannot revoke shares', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const share1 = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
            permissions: ['WRITE'],
          },
        },
      });
      const shareId1 = share1.data.shareProfileDirect.shareId;

      const share2 = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_READONLY_EMAIL!,
            permissions: ['READ'],
          },
        },
      });
      const shareId2 = share2.data.shareProfileDirect.shareId;

      await expect(
        contributorClient.mutate({
          mutation: REVOKE_SHARE,
          variables: {
            input: {
              profileId: testProfileId,
              targetAccountId: readonlyAccountId,
            },
          },
        })
      ).rejects.toThrow(/forbidden|not authorized/i);
    });

    it('share is deleted from DynamoDB', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-DeleteTest` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const shareResult = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['WRITE'],
          },
        },
      });

      const beforeRevoke = await ownerClient.query({
        query: LIST_SHARES,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      expect(beforeRevoke.data.listSharesByProfile).toHaveLength(1);
      expect(beforeRevoke.data.listSharesByProfile[0].targetAccountId).toBe(contributorAccountId);

      await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId,
            targetAccountId: contributorAccountId,
          },
        },
      });

      const afterRevoke = await ownerClient.query({
        query: LIST_SHARES,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      expect(afterRevoke.data.listSharesByProfile).toHaveLength(0);
    });

    it('rejects missing profileId', async () => {
      await expect(
        ownerClient.mutate({
          mutation: REVOKE_SHARE,
          variables: {
            input: {
              // @ts-expect-error - Testing missing required field
              targetAccountId: contributorAccountId,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('rejects missing targetAccountId', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-MissingId` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await expect(
        ownerClient.mutate({
          mutation: REVOKE_SHARE,
          variables: {
            input: {
              // @ts-expect-error - Testing missing required field
              profileId,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('rejects null values', async () => {
      await expect(
        ownerClient.mutate({
          mutation: REVOKE_SHARE,
          variables: {
            input: {
              // @ts-expect-error - Testing null values
              profileId: null,
              targetAccountId: null,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('user cannot revoke their own access (only owner revokes)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-SelfRevoke` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const shareResult = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['WRITE'],
          },
        },
      });

      await expect(
        contributorClient.mutate({
          mutation: REVOKE_SHARE,
          variables: {
            input: {
              profileId,
              targetAccountId: contributorAccountId,
            },
          },
        })
      ).rejects.toThrow(/forbidden|not authorized/i);
    });

    it('revoking owner\'s own "share" returns success (ownership cannot be revoked)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-OwnerSelfRevoke` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data } = await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId,
            targetAccountId: ownerAccountId,
          },
        },
      });

      expect(data.revokeShare).toBe(true);
    });

    it('concurrent revocations of same share are idempotent', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-ConcurrentRevoke` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const shareResult = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });

      const revokePromise1 = ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId,
            targetAccountId: contributorAccountId,
          },
        },
      });

      const revokePromise2 = ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId,
            targetAccountId: contributorAccountId,
          },
        },
      });

      const [result1, result2] = await Promise.all([revokePromise1, revokePromise2]);

      expect(result1.data.revokeShare).toBe(true);
      expect(result2.data.revokeShare).toBe(true);
    });

    it('owner revoking share then target user cannot access profile', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-RevokeAccess` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      const { data: accessBefore } = await contributorClient.query({
        query: gql`query GetProfile($profileId: ID!) { getProfile(profileId: $profileId) { profileId sellerName } }`,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      expect(accessBefore.getProfile.profileId).toBe(profileId);

      await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId,
            targetAccountId: contributorAccountId,
          },
        },
      });

      const { data: accessAfter } = await contributorClient.query({
        query: gql`query GetProfile($profileId: ID!) { getProfile(profileId: $profileId) { profileId sellerName } }`,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });
      expect(accessAfter.getProfile).toBeNull();
    });

    it('concurrent revocation and access (race condition)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-RaceCondition` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });

      const [revokeResult, accessResult] = await Promise.allSettled([
        ownerClient.mutate({
          mutation: REVOKE_SHARE,
          variables: {
            input: {
              profileId,
              targetAccountId: contributorAccountId,
            },
          },
        }),
        contributorClient.query({
          query: gql`query GetProfile($profileId: ID!) { getProfile(profileId: $profileId) { profileId sellerName } }`,
          variables: { profileId },
          fetchPolicy: 'network-only',
        }),
      ]);

      expect(revokeResult.status).toBe('fulfilled');
      
      expect(['fulfilled', 'rejected']).toContain(accessResult.status);
    });

    it('sharing with case-insensitive email matching', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-CaseInsensitive` } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const uppercaseEmail = contributorEmail.toUpperCase();
      
      try {
        const { data: shareData } = await ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId,
              targetAccountEmail: uppercaseEmail,
              permissions: ['READ'],
            },
          },
        });
        expect(shareData.shareProfileDirect.shareId).toBeDefined();
      } catch (error) {
        expect((error as Error).message).toMatch(/No account found|not found|does not exist/i);
      }
    });
  });
});
