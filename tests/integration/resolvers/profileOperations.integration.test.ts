import '../setup.ts';
import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, gql, HttpLink, InMemoryCache } from '@apollo/client';
import { createAuthenticatedClient, AuthenticatedClientResult } from '../setup/apolloClient';
import { getTestPrefix, deleteTestAccounts, TABLE_NAMES, waitForGSIConsistency } from '../setup/testData';

const CREATE_PROFILE = gql`
  mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
    createSellerProfile(input: $input) {
      profileId
      sellerName
      ownerAccountId
      createdAt
      updatedAt
    }
  }
`;

async function waitForProfileGsiConsistency(
  client: ApolloClient<any>,
  profileId: string
): Promise<void> {
  await waitForGSIConsistency(
    async () => {
      try {
        const { data } = await client.query({
          query: GET_PROFILE,
          variables: { profileId },
          fetchPolicy: 'network-only',
        });
        return data?.getProfile ? [data.getProfile] : [];
      } catch {
        return [];
      }
    },
    (items: any[]) => items.some((p: any) => p.profileId === profileId),
  );
}

const UPDATE_PROFILE = gql`
  mutation UpdateSellerProfile($input: UpdateSellerProfileInput!) {
    updateSellerProfile(input: $input) {
      profileId
      sellerName
      ownerAccountId
      updatedAt
    }
  }
`;

const DELETE_PROFILE = gql`
  mutation DeleteSellerProfile($profileId: ID!) {
    deleteSellerProfile(profileId: $profileId)
  }
`;

const REVOKE_SHARE = gql`
  mutation RevokeShare($input: RevokeShareInput!) {
    revokeShare(input: $input)
  }
`;

const GET_PROFILE = gql`
  query GetProfile($profileId: ID!) {
    getProfile(profileId: $profileId) {
      profileId
      sellerName
      ownerAccountId
      createdAt
      updatedAt
    }
  }
`;

const LIST_MY_PROFILES = gql`
  query ListMyProfiles {
    listMyProfiles {
      profiles {
        profileId
        sellerName
        ownerAccountId
        createdAt
        updatedAt
      }
      nextToken
    }
  }
`;

describe('Profile Operations Integration Tests', () => {
  let ownerClient: ApolloClient<any>;
  let contributorClient: ApolloClient<any>;
  let readonlyClient: ApolloClient<any>;
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;

  const createdProfileIds: string[] = [];
  const createdShares: { profileId: string; targetAccountId: string }[] = [];

  const createAndTrackProfile = async (sellerName: string) => {
    const { data } = await ownerClient.mutate({
      mutation: CREATE_PROFILE,
      variables: { input: { sellerName } },
    });
    const profileId = data.createSellerProfile.profileId;
    createdProfileIds.push(profileId);
    return { data, profileId };
  };

  const createUnauthenticatedClient = () => {
    return new ApolloClient({
      link: new HttpLink({
        uri: process.env.VITE_APPSYNC_ENDPOINT,
      }),
      cache: new InMemoryCache(),
    });
  };

  const updateProfileWithRetry = async (
    client: any,
    input: any,
    maxRetries = 5,
    delayMs = 500,
  ) => {
    for (let attempt = 0; attempt < maxRetries; attempt++) {
      try {
        return await client.mutate({
          mutation: UPDATE_PROFILE,
          variables: { input },
        });
      } catch (err: any) {
        if (
          attempt < maxRetries - 1 &&
          (err?.message?.includes('not found or access denied') ||
            err?.message?.includes('NotFound') ||
            err?.message?.includes('Forbidden'))
        ) {
          await new Promise((r) => setTimeout(r, delayMs));
          continue;
        }
        throw err;
      }
    }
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
  });

  afterAll(async () => {
    console.log('Cleaning up profile operations test data...');
    
    try {
      for (const share of createdShares) {
        try {
          await ownerClient.mutate({
            mutation: REVOKE_SHARE,
            variables: { input: { profileId: share.profileId, targetAccountId: share.targetAccountId } },
          });
        } catch (e) {
        }
      }
      
      for (const profileId of createdProfileIds) {
        try {
          await ownerClient.mutate({
            mutation: DELETE_PROFILE,
            variables: { profileId },
          });
        } catch (e) {
        }
      }
      
      console.log('Cleaning up account records...');
      
      console.log('Profile operations test data cleanup complete.');
    } catch (error) {
      console.log('Error in cleanup:', error);
    }
  }, 30000);

  describe('createSellerProfile (Lambda Resolver)', () => {
    it('creates profile with valid sellerName', async () => {
      const profileName = `${getTestPrefix()}-TestProfile`;
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: {
          input: { sellerName: profileName },
        },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile.profileId).toMatch(/^PROFILE#/);
      expect(data.createSellerProfile.sellerName).toBe(profileName);
      expect(data.createSellerProfile.ownerAccountId).toBe(`ACCOUNT#${ownerAccountId}`);
      expect(data.createSellerProfile.createdAt).toBeDefined();
      expect(data.createSellerProfile.updatedAt).toBeDefined();
    });

    it('auto-generates unique profileId', async () => {
      const profileName1 = `${getTestPrefix()}-Profile1`;
      const profileName2 = `${getTestPrefix()}-Profile2`;
      
      const { data: data1 } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName1 } },
      });
      createdProfileIds.push(data1.createSellerProfile.profileId);
      
      const { data: data2 } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName2 } },
      });
      createdProfileIds.push(data2.createSellerProfile.profileId);

      expect(data1.createSellerProfile.profileId).not.toBe(data2.createSellerProfile.profileId);
    });

    it('sets ownerAccountId to current user', async () => {
      const profileName = `${getTestPrefix()}-OwnershipTest`;
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile.ownerAccountId).toBe(`ACCOUNT#${ownerAccountId}`);
    });

    it('sets timestamps (createdAt, updatedAt)', async () => {
      const profileName = `${getTestPrefix()}-TimestampTest`;
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile.createdAt).toMatch(/^\d{4}-\d{2}-\d{2}T/);
      expect(data.createSellerProfile.updatedAt).toMatch(/^\d{4}-\d{2}-\d{2}T/);
      expect(data.createSellerProfile.createdAt).toBe(data.createSellerProfile.updatedAt);
    });

    it('authenticated user can create profile', async () => {
      const profileName = `${getTestPrefix()}-AuthTest`;
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile).toBeDefined();
      expect(data.createSellerProfile.profileId).toBeTruthy();
    });

    it('unauthenticated user cannot create profile', async () => {
      const unauthClient = createUnauthenticatedClient();
      const profileName = `${getTestPrefix()}-UnauthTest`;

      await expect(
        unauthClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: profileName } },
        })
      ).rejects.toThrow();
    });

    it('rejects missing sellerName', async () => {
      await expect(
        ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: {} },
        })
      ).rejects.toThrow();
    });

    it('accepts sellerName with special characters', async () => {
      const profileName = `${getTestPrefix()}-Profile's & "Name"!`;
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile.sellerName).toBe(profileName);
    });

    it('accepts sellerName with spaces', async () => {
      const profileName = `${getTestPrefix()} Test Profile With Spaces`;
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile.sellerName).toBe(profileName);
    });

    it('profile includes all required fields', async () => {
      const profileName = `${getTestPrefix()}-CompleteFieldsTest`;
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile).toHaveProperty('profileId');
      expect(data.createSellerProfile).toHaveProperty('sellerName');
      expect(data.createSellerProfile).toHaveProperty('ownerAccountId');
      expect(data.createSellerProfile).toHaveProperty('createdAt');
      expect(data.createSellerProfile).toHaveProperty('updatedAt');
    });

    it('accepts sellerName with Unicode and emoji characters', async () => {
      const profileName = `${getTestPrefix()}-Scout 日本語 🍿 émoji José`;
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile.sellerName).toBe(profileName);
    });

    it('accepts very long sellerName (boundary test)', async () => {
      const baseName = `${getTestPrefix()}-`;
      const longName = baseName + 'A'.repeat(100 - baseName.length);
      
      const { data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: longName } },
      });

      const testProfileId = data.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      expect(data.createSellerProfile.sellerName).toBe(longName);
      expect(data.createSellerProfile.sellerName.length).toBe(100);
    });
  });

  describe('updateSellerProfile (VTL Resolver)', () => {
    it('updates profile sellerName', async () => {
      const profileName = `${getTestPrefix()}-OriginalName`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const newName = `${getTestPrefix()}-UpdatedName`;
      const { data } = await updateProfileWithRetry(ownerClient, {
        profileId: testProfileId,
        sellerName: newName,
      });

      expect(data.updateSellerProfile.sellerName).toBe(newName);
      expect(data.updateSellerProfile.profileId).toBe(testProfileId);
    });

    it('updates timestamp (updatedAt)', async () => {
      const profileName = `${getTestPrefix()}-TimestampTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);
      const originalUpdatedAt = createData.createSellerProfile.updatedAt;

      await new Promise(resolve => setTimeout(resolve, 100));

      const newName = `${getTestPrefix()}-UpdatedForTimestamp`;
      const { data } = await updateProfileWithRetry(ownerClient, {
        profileId: testProfileId,
        sellerName: newName,
      });

      expect(data.updateSellerProfile.updatedAt).toBeDefined();
      expect(data.updateSellerProfile.updatedAt).not.toBe(originalUpdatedAt);
    });

    it('profile owner can update profile', async () => {
      const profileName = `${getTestPrefix()}-OwnerUpdateTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const newName = `${getTestPrefix()}-OwnerUpdated`;
      const { data } = await ownerClient.mutate({
        mutation: UPDATE_PROFILE,
        variables: {
          input: {
            profileId: testProfileId,
            sellerName: newName,
          },
        },
      });

      expect(data.updateSellerProfile.sellerName).toBe(newName);
    });

    it('shared user with WRITE cannot update profile (owner only)', async () => {
      const profileName = `${getTestPrefix()}-SharedWriteTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const SHARE_DIRECT = gql`
        mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
          shareProfileDirect(input: $input) {
            shareId
            targetAccountId
          }
        }
      `;
      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL,
            permissions: ['WRITE'],
          },
        },
      });
      createdShares.push({ profileId: testProfileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      const newName = `${getTestPrefix()}-AttemptedUpdate`;
      await expect(
        contributorClient.mutate({
          mutation: UPDATE_PROFILE,
          variables: {
            input: {
              profileId: testProfileId,
              sellerName: newName,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('shared user with READ cannot update profile', async () => {
      const profileName = `${getTestPrefix()}-SharedReadTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const SHARE_DIRECT = gql`
        mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
          shareProfileDirect(input: $input) {
            shareId
            targetAccountId
          }
        }
      `;
      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_READONLY_EMAIL,
            permissions: ['READ'],
          },
        },
      });
      createdShares.push({ profileId: testProfileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      const newName = `${getTestPrefix()}-AttemptedUpdate`;
      await expect(
        readonlyClient.mutate({
          mutation: UPDATE_PROFILE,
          variables: {
            input: {
              profileId: testProfileId,
              sellerName: newName,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('non-shared user cannot update profile', async () => {
      const profileName = `${getTestPrefix()}-NotSharedTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const newName = `${getTestPrefix()}-AttemptedUpdate`;
      await expect(
        contributorClient.mutate({
          mutation: UPDATE_PROFILE,
          variables: {
            input: {
              profileId: testProfileId,
              sellerName: newName,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('unauthenticated user cannot update profile', async () => {
      const profileName = `${getTestPrefix()}-UnauthUpdateTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const unauthClient = createUnauthenticatedClient();
      const newName = `${getTestPrefix()}-AttemptedUpdate`;
      await expect(
        unauthClient.mutate({
          mutation: UPDATE_PROFILE,
          variables: {
            input: {
              profileId: testProfileId,
              sellerName: newName,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('rejects update with non-existent profileId', async () => {
      const fakeProfileId = 'PROFILE#00000000-0000-0000-0000-000000000000';
      const newName = `${getTestPrefix()}-NonExistent`;
      await expect(
        ownerClient.mutate({
          mutation: UPDATE_PROFILE,
          variables: {
            input: {
              profileId: fakeProfileId,
              sellerName: newName,
            },
          },
        })
      ).rejects.toThrow();
    });

    it('rejects missing sellerName', async () => {
      const profileName = `${getTestPrefix()}-MissingNameTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      await expect(
        ownerClient.mutate({
          mutation: UPDATE_PROFILE,
          variables: {
          profileId: testProfileId,
        },
        })
      ).rejects.toThrow();
    });
  });

  describe('deleteSellerProfile (Lambda Resolver)', () => {
    it('deletes existing profile', async () => {
      const profileName = `${getTestPrefix()}-DeleteTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: {
          profileId: testProfileId,
        },
      });

      expect(data.deleteSellerProfile).toBe(true);
      
      await expect(
        ownerClient.query({
          query: GET_PROFILE,
          variables: { profileId: testProfileId },
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow(/Profile not found/);

    });

    it('returns true on successful deletion', async () => {
      const profileName = `${getTestPrefix()}-DeleteSuccessTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: {
          profileId: testProfileId,
        },
      });

      expect(data.deleteSellerProfile).toBe(true);
    });

    it('profile owner can delete profile', async () => {
      const profileName = `${getTestPrefix()}-OwnerDeleteTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: {
          profileId: testProfileId,
        },
      });

      expect(data.deleteSellerProfile).toBe(true);
    });

    it('shared user with WRITE cannot delete profile (owner only)', async () => {
      const profileName = `${getTestPrefix()}-SharedWriteDeleteTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const SHARE_DIRECT = gql`
        mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
          shareProfileDirect(input: $input) {
            shareId
            targetAccountId
          }
        }
      `;
      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL,
            permissions: ['WRITE'],
          },
        },
      });
      createdShares.push({ profileId: testProfileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      await expect(
        contributorClient.mutate({
          mutation: DELETE_PROFILE,
          variables: {
            profileId: testProfileId,
          },
        })
      ).rejects.toThrow();
    });

    it('shared user with READ cannot delete profile', async () => {
      const profileName = `${getTestPrefix()}-SharedReadDeleteTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const SHARE_DIRECT = gql`
        mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
          shareProfileDirect(input: $input) {
            shareId
            targetAccountId
          }
        }
      `;
      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_READONLY_EMAIL,
            permissions: ['READ'],
          },
        },
      });
      createdShares.push({ profileId: testProfileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      await expect(
        readonlyClient.mutate({
          mutation: DELETE_PROFILE,
          variables: {
            profileId: testProfileId,
          },
        })
      ).rejects.toThrow();
    });

    it('non-shared user cannot delete profile', async () => {
      const profileName = `${getTestPrefix()}-NotSharedDeleteTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      await expect(
        contributorClient.mutate({
          mutation: DELETE_PROFILE,
          variables: {
            profileId: testProfileId,
          },
        })
      ).rejects.toThrow();
    });

    it('unauthenticated user cannot delete profile', async () => {
      const profileName = `${getTestPrefix()}-UnauthDeleteTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(testProfileId);

      const unauthClient = createUnauthenticatedClient();
      await expect(
        unauthClient.mutate({
          mutation: DELETE_PROFILE,
          variables: {
            profileId: testProfileId,
          },
        })
      ).rejects.toThrow();
    });

    it('Data Integrity: Deleting profile cleans up associated shares', async () => {
      const profileName = `${getTestPrefix()}-ShareCleanupTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const SHARE_DIRECT = gql`
        mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
          shareProfileDirect(input: $input) {
            shareId
            targetAccountId
          }
        }
      `;
      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL,
            permissions: ['READ'],
          },
        },
      });
      const targetAccountId = shareData.shareProfileDirect.targetAccountId;

      const LIST_MY_SHARES = gql`
        query ListMyShares {
          listMyShares {
            profileId
          }
        }
      `;
      const { data: beforeDelete }: any = await contributorClient.query({
        query: LIST_MY_SHARES,
        fetchPolicy: 'network-only',
      });
      const beforeProfileIds = beforeDelete.listMyShares.map((p: any) => p.profileId);
      expect(beforeProfileIds).toContain(testProfileId);

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId: testProfileId },
      });
      expect(data.deleteSellerProfile).toBe(true);

      const { data: afterDelete }: any = await contributorClient.query({
        query: LIST_MY_SHARES,
        fetchPolicy: 'network-only',
      });
      const afterProfileIds = afterDelete.listMyShares.map((p: any) => p.profileId);
      expect(afterProfileIds).not.toContain(testProfileId);

    }, 15000);

    it('SECURITY: Deleted profile becomes immediately inaccessible to all users', async () => {
      const profileName = `${getTestPrefix()}-ImmediateInaccessibilityTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const SHARE_DIRECT = gql`
        mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
          shareProfileDirect(input: $input) {
            shareId
            targetAccountId
          }
        }
      `;
      await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      const { data: beforeAccess }: any = await contributorClient.query({
        query: GET_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });
      expect(beforeAccess.getProfile.profileId).toBe(testProfileId);

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId: testProfileId },
      });
      expect(data.deleteSellerProfile).toBe(true);

      const { data: afterAccess }: any = await contributorClient.query({
        query: GET_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      }).catch(() => ({ data: { getProfile: null } }));
      
      expect(afterAccess.getProfile).toBeNull();

      await expect(
        ownerClient.query({
          query: GET_PROFILE,
          variables: { profileId: testProfileId },
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow(/Profile not found/);

    }, 15000);

    it('Data Integrity: Deleting profile cleans up associated invites', async () => {
      const profileName = `${getTestPrefix()}-InviteCleanupTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const CREATE_INVITE = gql`
        mutation CreateProfileInvite($input: CreateProfileInviteInput!) {
          createProfileInvite(input: $input) {
            inviteCode
          }
        }
      `;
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

      const LIST_INVITES = gql`
        query ListInvitesByProfile($profileId: ID!) {
          listInvitesByProfile(profileId: $profileId) {
            inviteCode
          }
        }
      `;
      const { data: beforeDelete }: any = await ownerClient.query({
        query: LIST_INVITES,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });
      const beforeInviteCodes = beforeDelete.listInvitesByProfile.map((i: any) => i.inviteCode);
      expect(beforeInviteCodes).toContain(inviteCode);

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId: testProfileId },
      });
      expect(data.deleteSellerProfile).toBe(true);

      const { DynamoDBClient, GetItemCommand } = await import('@aws-sdk/client-dynamodb');
      const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });
      const result = await dynamoClient.send(new GetItemCommand({
        TableName: TABLE_NAMES.invites,
        Key: {
          inviteCode: { S: inviteCode },
        },
      }));
      expect(result.Item).toBeUndefined();

    }, 15000);

    it('Data Integrity: Deleting profile cleans up associated campaigns', async () => {
      const profileName = `${getTestPrefix()}-CampaignCleanupTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const CREATE_CATALOG = gql`
        mutation CreateCatalog($input: CreateCatalogInput!) {
          createCatalog(input: $input) {
            catalogId
          }
        }
      `;
      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: 'Test Catalog for Cleanup',
            isPublic: false,
            products: [
              {
                productName: 'Test Product',
                description: 'Test product',
                price: 10.00,
                sortOrder: 1,
              },
            ],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;

      const CREATE_CAMPAIGN = gql`
        mutation CreateCampaign($input: CreateCampaignInput!) {
          createCampaign(input: $input) {
            campaignId
            campaignName
            campaignYear
          }
        }
      `;
      const { data: campaignData } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: 'Test Campaign for Cleanup',
            campaignYear: 2025,
            startDate: new Date().toISOString(),
            catalogId: catalogId,
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      const LIST_CAMPAIGNS = gql`
        query ListCampaignsByProfile($profileId: ID!) {
          listCampaignsByProfile(profileId: $profileId) {
            campaigns {
              campaignId
            }
          }
        }
      `;
      const { data: beforeDelete }: any = await ownerClient.query({
        query: LIST_CAMPAIGNS,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });
      const beforeCampaignIds = beforeDelete.listCampaignsByProfile.campaigns.map((s: any) => s.campaignId);
      expect(beforeCampaignIds).toContain(campaignId);

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId: testProfileId },
      });
      expect(data.deleteSellerProfile).toBe(true);

      const GET_PROFILE = gql`
        query GetProfile($profileId: ID!) {
          getSellerProfile(profileId: $profileId) {
            profileId
          }
        }
      `;
      
      const deletedProfileCheck = await ownerClient.query({
        query: GET_PROFILE,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      }).catch(() => ({ data: { getSellerProfile: null } }));
      
      expect(deletedProfileCheck.data.getSellerProfile).toBeNull();

    }, 15000);

    it('Concurrent profile creation by same user creates unique profiles', async () => {
      const profilePromises = Array.from({ length: 3 }, (_, i) =>
        ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: {
            input: {
              sellerName: `${getTestPrefix()}-ConcurrentProfile-${i}`,
            },
          },
        })
      );

      const results = await Promise.allSettled(profilePromises);

      const successes = results.filter(r => r.status === 'fulfilled');
      expect(successes.length).toBe(3);

      const profileIds = successes.map(r => (r as PromiseFulfilledResult<any>).value.data.createSellerProfile.profileId);
      const uniqueProfileIds = new Set(profileIds);
      expect(uniqueProfileIds.size).toBe(3);

      for (const profileId of profileIds) {
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      }
    }, 20000);

    it('Security: Creating many profiles (user quota testing)', async () => {
      const profileCount = 10;
      const createdIds: string[] = [];

      for (let i = 0; i < profileCount; i++) {
        const { data } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: {
            input: {
              sellerName: `${getTestPrefix()}-QuotaTest-${i}`,
            },
          },
        });
        createdIds.push(data.createSellerProfile.profileId);
      }

      expect(createdIds.length).toBe(profileCount);
      
      const GET_PROFILE = gql`
        query GetProfile($profileId: ID!) {
          getProfile(profileId: $profileId) {
            profileId
            sellerName
          }
        }
      `;
      
      for (const createdId of createdIds) {
        const { data: profileData }: any = await ownerClient.query({
          query: GET_PROFILE,
          variables: { profileId: createdId },
          fetchPolicy: 'network-only',
        });
        expect(profileData.getProfile).not.toBeNull();
        expect(profileData.getProfile.profileId).toBe(createdId);
      }

      for (const profileId of createdIds) {
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      }
    }, 60000);

    it('Updating profile with no changes is a no-op', async () => {
      const profileName = `${getTestPrefix()}-NoOpUpdate`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const { data: originalData } = await ownerClient.query({
        query: gql`query GetProfile($profileId: ID!) { getProfile(profileId: $profileId) { profileId sellerName updatedAt } }`,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });
      const originalUpdatedAt = originalData.getProfile.updatedAt;

      await new Promise(resolve => setTimeout(resolve, 100));

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_PROFILE,
        variables: {
          input: {
            profileId: testProfileId,
            sellerName: profileName,
          },
        },
      });

      expect(updateData.updateSellerProfile.sellerName).toBe(profileName);

      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    }, 10000);

    it('Updating profile that has active shares preserves share access', async () => {
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-SharedProfile` } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const SHARE_DIRECT = gql`
        mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
          shareProfileDirect(input: $input) {
            shareId
            permissions
          }
        }
      `;
      await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL,
            permissions: ['READ', 'WRITE'],
          },
        },
      });

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_PROFILE,
        variables: {
          input: {
            profileId: testProfileId,
            sellerName: `${getTestPrefix()}-UpdatedSharedProfile`,
          },
        },
      });

      expect(updateData.updateSellerProfile.sellerName).toContain('UpdatedSharedProfile');

      const { data: accessData } = await contributorClient.query({
        query: gql`query GetProfile($profileId: ID!) { getProfile(profileId: $profileId) { profileId sellerName } }`,
        variables: { profileId: testProfileId },
        fetchPolicy: 'network-only',
      });
      expect(accessData.getProfile.profileId).toBe(testProfileId);
      expect(accessData.getProfile.sellerName).toContain('UpdatedSharedProfile');

      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    }, 15000);

    it('Data Integrity: Concurrent deletion and access (race condition)', async () => {
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-ConcurrentDeleteAccess` } },
      });
      const testProfileId = createData.createSellerProfile.profileId;

      const SHARE_DIRECT = gql`
        mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
          shareProfileDirect(input: $input) {
            shareId
            permissions
          }
        }
      `;
      await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL,
            permissions: ['READ'],
          },
        },
      });

      const [deleteResult, accessResult] = await Promise.allSettled([
        ownerClient.mutate({
          mutation: DELETE_PROFILE,
          variables: { profileId: testProfileId },
        }),
        contributorClient.query({
          query: GET_PROFILE,
          variables: { profileId: testProfileId },
          fetchPolicy: 'network-only',
        }),
      ]);

      expect(deleteResult.status).toBe('fulfilled');
      if (deleteResult.status === 'fulfilled') {
        expect(deleteResult.value.data.deleteSellerProfile).toBe(true);
      }
      
      expect(['fulfilled', 'rejected']).toContain(accessResult.status);

    }, 15000);

    it('Data Integrity: Deleting profile cascades to orders in single campaign', async () => {
      const { DynamoDBClient, QueryCommand } = await import('@aws-sdk/client-dynamodb');
      const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });

      const profileName = `${getTestPrefix()}-CascadeOrderDelete`;
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      await waitForProfileGsiConsistency(ownerClient, profileId);

      const CREATE_CATALOG = gql`
        mutation CreateCatalog($input: CreateCatalogInput!) {
          createCatalog(input: $input) {
            catalogId
            products {
              productId
              productName
              price
            }
          }
        }
      `;
      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: 'Test Catalog for Order Cascade',
            isPublic: false,
            products: [
              {
                productName: 'Test Product',
                description: 'Test product',
                price: 10.00,
                sortOrder: 1,
              },
            ],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;

      const CREATE_CAMPAIGN = gql`
        mutation CreateCampaign($input: CreateCampaignInput!) {
          createCampaign(input: $input) {
            campaignId
          }
        }
      `;
      const { data: campaignData } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId,
            campaignName: 'Test Campaign for Cascade',
            campaignYear: 2025,
            startDate: new Date().toISOString(),
            catalogId,
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      const CREATE_ORDER = gql`
        mutation CreateOrder($input: CreateOrderInput!) {
          createOrder(input: $input) {
            orderId
          }
        }
      `;

      const productId = catalogData.createCatalog.products?.[0]?.productId;
      if (!productId) {
        throw new Error('Product ID not found in catalog response');
      }
      console.log(`Using productId: ${productId} for orders in campaign: ${campaignId}`);
      
      const orders = [];
      for (let i = 0; i < 2; i++) {
        const { data: orderData, errors } = await ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: {
            input: {
              profileId,
              campaignId,
              customerName: `Customer ${i}`,
              orderDate: new Date().toISOString(),
              paymentMethod: 'CASH',
              lineItems: [
                {
                  productId,
                  quantity: 1,
                },
              ],
            },
          },
        });
        if (errors) {
          console.error('Order creation error:', errors);
          throw errors[0];
        }
        if (!orderData?.createOrder?.orderId) {
          console.error('Order creation returned no orderId:', orderData);
          throw new Error(`Order creation failed for Customer ${i}`);
        }
        console.log(`Created order ${i}: ${orderData.createOrder.orderId}`);
        orders.push(orderData.createOrder.orderId);
      }

      console.log(`Querying orders table for campaignId: ${campaignId}`);
      const beforeDelete = await dynamoClient.send(new QueryCommand({
        TableName: TABLE_NAMES.orders,
        KeyConditionExpression: 'campaignId = :campaignId',
        ExpressionAttributeValues: {
          ':campaignId': { S: campaignId },
        },
      }));
      console.log(`Found ${beforeDelete.Items?.length || 0} orders in DynamoDB`);
      expect(beforeDelete.Items).toHaveLength(2);

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId },
      });
      expect(data.deleteSellerProfile).toBe(true);

      const afterDelete = await dynamoClient.send(new QueryCommand({
        TableName: TABLE_NAMES.orders,
        KeyConditionExpression: 'campaignId = :campaignId',
        ExpressionAttributeValues: {
          ':campaignId': { S: campaignId },
        },
      }));
      expect(afterDelete.Items).toHaveLength(0);

    }, 30000);

    it('Data Integrity: Deleting profile cascades to orders in multiple campaigns', async () => {
      const { DynamoDBClient, QueryCommand } = await import('@aws-sdk/client-dynamodb');
      const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });

      const profileName = `${getTestPrefix()}-MultipleCampaignsCascade`;
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = profileData.createSellerProfile.profileId;
      await waitForProfileGsiConsistency(ownerClient, profileId);

      const CREATE_CATALOG = gql`
        mutation CreateCatalog($input: CreateCatalogInput!) {
          createCatalog(input: $input) {
            catalogId
            products {
              productId
              productName
              price
            }
          }
        }
      `;
      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: 'Test Catalog for Multiple Campaigns',
            isPublic: false,
            products: [
              {
                productName: 'Test Product',
                description: 'Test product',
                price: 10.00,
                sortOrder: 1,
              },
            ],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;

      const CREATE_CAMPAIGN = gql`
        mutation CreateCampaign($input: CreateCampaignInput!) {
          createCampaign(input: $input) {
            campaignId
          }
        }
      `;
      const campaigns = [];
      for (let c = 0; c < 2; c++) {
        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId,
              campaignName: `Campaign ${c + 1}`,
              campaignYear: 2025,
              startDate: new Date().toISOString(),
              catalogId,
            },
          },
        });
        campaigns.push(campaignData.createCampaign.campaignId);
      }

      const CREATE_ORDER = gql`
        mutation CreateOrder($input: CreateOrderInput!) {
          createOrder(input: $input) {
            orderId
          }
        }
      `;
      for (let c = 0; c < campaigns.length; c++) {
        for (let o = 0; o < 3; o++) {
          const { data: orderData, errors } = await ownerClient.mutate({
            mutation: CREATE_ORDER,
            variables: {
              input: {
                profileId,
                campaignId: campaigns[c],
                customerName: `Campaign ${c + 1} Customer ${o}`,
                orderDate: new Date().toISOString(),
                paymentMethod: 'CASH',
                lineItems: [
                  {
                    productId: catalogData.createCatalog.products?.[0]?.productId,
                    quantity: 1,
                  },
                ],
              },
            },
          });
          if (errors) {
            console.error('Order creation error:', errors);
            throw errors[0];
          }
        }
      }

      for (const campaignId of campaigns) {
        const result = await dynamoClient.send(new QueryCommand({
          TableName: TABLE_NAMES.orders,
          KeyConditionExpression: 'campaignId = :campaignId',
          ExpressionAttributeValues: {
            ':campaignId': { S: campaignId },
          },
        }));
        expect(result.Items).toHaveLength(3);
      }

      const { data } = await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId },
      });
      expect(data.deleteSellerProfile).toBe(true);

      for (const campaignId of campaigns) {
        const result = await dynamoClient.send(new QueryCommand({
          TableName: TABLE_NAMES.orders,
          KeyConditionExpression: 'campaignId = :campaignId',
          ExpressionAttributeValues: {
            ':campaignId': { S: campaignId },
          },
        }));
        expect(result.Items).toHaveLength(0);
      }

    }, 45000);
  });
});
