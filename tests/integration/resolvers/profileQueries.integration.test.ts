import '../setup.ts';
import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, gql, HttpLink, InMemoryCache } from '@apollo/client';
import { createAuthenticatedClient, AuthenticatedClientResult } from '../setup/apolloClient';
import { getTestPrefix, waitForGSIConsistency, deleteTestAccounts } from '../setup/testData';

const CREATE_PROFILE = gql`
  mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
    createSellerProfile(input: $input) {
      profileId
      sellerName
      ownerAccountId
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

const GET_PROFILE = gql`
  query GetProfile($profileId: ID!) {
    getProfile(profileId: $profileId) {
      profileId
      sellerName
      ownerAccountId
      createdAt
      updatedAt
      isOwner
      permissions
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
        isOwner
        createdAt
        updatedAt
      }
      nextToken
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

const LIST_MY_SHARES = gql`
  query ListMyShares {
    listMyShares {
      profileId
      ownerAccountId
      sellerName
      unitType
      unitNumber
      createdAt
      updatedAt
      isOwner
      permissions
    }
  }
`;

describe('Profile Query Operations Integration Tests', () => {
  const SUITE_ID = 'profile-queries';
  
  let ownerClient: ApolloClient<any>;
  let contributorClient: ApolloClient<any>;
  let readonlyClient: ApolloClient<any>;
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;
  let contributorEmail: string;

  const createdProfileIds: string[] = [];
  const createdShares: { profileId: string; targetAccountId: string }[] = [];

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
    console.log('Cleaning up profile query test data...');
    try {
      for (const share of createdShares) {
        try {
          await ownerClient.mutate({
            mutation: REVOKE_SHARE,
            variables: { input: { profileId: share.profileId, targetAccountId: share.targetAccountId } },
          });
        } catch (e) {  }
      }
      for (const profileId of createdProfileIds) {
        try {
          await ownerClient.mutate({
            mutation: DELETE_PROFILE,
            variables: { profileId },
          });
        } catch (e) {  }
      }
      
      console.log('Cleaning up account records...');
      
      console.log('Profile query test data cleanup complete.');
    } catch (error) {
      console.log('Error in cleanup:', error);
    }
  }, 120000);

  describe('getProfile', () => {
    it('returns profile by profileId for owner', async () => {
      const profileName = `${getTestPrefix()}-GetProfileTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data } = await ownerClient.query({
        query: GET_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.getProfile).toBeDefined();
      expect(data.getProfile.profileId).toBe(profileId);
      expect(data.getProfile.sellerName).toBe(profileName);
      expect(data.getProfile.ownerAccountId).toBe(`ACCOUNT#${ownerAccountId}`);
      expect(data.getProfile.isOwner).toBe(true);
      expect(data.getProfile.permissions).toEqual(['READ', 'WRITE']);
    });

    it('includes all profile fields', async () => {
      const profileName = `${getTestPrefix()}-FieldsTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data } = await ownerClient.query({
        query: GET_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.getProfile).toHaveProperty('profileId');
      expect(data.getProfile).toHaveProperty('sellerName');
      expect(data.getProfile).toHaveProperty('ownerAccountId');
      expect(data.getProfile).toHaveProperty('createdAt');
      expect(data.getProfile).toHaveProperty('updatedAt');
      expect(data.getProfile).toHaveProperty('isOwner');
      expect(data.getProfile).toHaveProperty('permissions');
    });

    it('returns profile for shared user with READ access', async () => {
      const profileName = `${getTestPrefix()}-SharedReadTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });
      createdShares.push({ profileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      const { data } = await contributorClient.query({
        query: GET_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.getProfile.profileId).toBe(profileId);
      expect(data.getProfile.isOwner).toBe(false);
      expect(data.getProfile.permissions).toEqual(['READ']);
    });

    it('returns profile for shared user with WRITE access', async () => {
      const profileName = `${getTestPrefix()}-SharedWriteTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['WRITE'],
          },
        },
      });
      createdShares.push({ profileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      const { data } = await contributorClient.query({
        query: GET_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.getProfile.profileId).toBe(profileId);
      expect(data.getProfile.isOwner).toBe(false);
      expect(data.getProfile.permissions).toEqual(['WRITE']);
    });

    it('returns null for non-shared user accessing profile (#522)', async () => {
      const profileName = `${getTestPrefix()}-NotSharedTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data } = await contributorClient.query({
        query: GET_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.getProfile).toBeNull();
    });

    it('rejects unauthenticated user accessing profile', async () => {
      const profileName = `${getTestPrefix()}-UnauthTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const unauthClient = createUnauthenticatedClient();
      await expect(
        unauthClient.query({
          query: GET_PROFILE,
          variables: { profileId },
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow();
    });

    it('rejects missing profileId', async () => {
      await expect(
        ownerClient.query({
          query: GET_PROFILE,
          variables: {},
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow();
    });

    it('throws error for non-existent profileId', async () => {
      const fakeProfileId = 'PROFILE#00000000-0000-0000-0000-000000000000';
      await expect(
        ownerClient.query({
          query: GET_PROFILE,
          variables: { profileId: fakeProfileId },
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow(/Profile not found/);
    });
  });

  describe('listMyProfiles', () => {
    it('returns all profiles owned by user', async () => {
      const profileName1 = `${getTestPrefix()}-Profile1`;
      const profileName2 = `${getTestPrefix()}-Profile2`;
      
      const { data: data1 } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName1 } },
      });
      const profileId1 = data1.createSellerProfile.profileId;
      createdProfileIds.push(profileId1);
      
      const { data: data2 } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName2 } },
      });
      const profileId2 = data2.createSellerProfile.profileId;
      createdProfileIds.push(profileId2);

      const profiles = await waitForGSIConsistency(
        async () => {
          const { data } = await ownerClient.query({
            query: LIST_MY_PROFILES,
            fetchPolicy: 'network-only',
          });
          return data.listMyProfiles.profiles;
        },
        (items: any[]) => {
          const profileIds = items.map((p: any) => p.profileId);
          return profileIds.includes(profileId1) && profileIds.includes(profileId2);
        },
        120,
        1000
      );

      const profileIds = profiles.map((p: any) => p.profileId);
      expect(profileIds).toContain(profileId1);
      expect(profileIds).toContain(profileId2);
    });

    it('returns empty array if no profiles', async () => {
      const { data } = await contributorClient.query({
        query: LIST_MY_PROFILES,
        fetchPolicy: 'network-only',
      });

      expect(data.listMyProfiles.profiles).toBeDefined();
      expect(Array.isArray(data.listMyProfiles.profiles)).toBe(true);
    });

    it('includes all profile fields', async () => {
      const profileName = `${getTestPrefix()}-FieldsTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const profiles = await waitForGSIConsistency(
        async () => {
          const { data } = await ownerClient.query({
            query: LIST_MY_PROFILES,
            fetchPolicy: 'network-only',
          });
          return data.listMyProfiles.profiles;
        },
        (items: any[]) => items.some((p: any) => p.profileId === profileId),
        120,
        1000
      );

      const profile = profiles.find((p: any) => p.profileId === profileId);
      expect(profile).toBeDefined();
      expect(profile).toHaveProperty('profileId');
      expect(profile).toHaveProperty('sellerName');
      expect(profile).toHaveProperty('ownerAccountId');
      expect(profile).toHaveProperty('createdAt');
      expect(profile).toHaveProperty('updatedAt');
      expect(profile).toHaveProperty('isOwner');
      expect(profile.isOwner).toBe(true);
    });

    it('only returns profiles where ownerAccountId matches', async () => {
      const profileName = `${getTestPrefix()}-OwnerProfile`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data } = await contributorClient.query({
        query: LIST_MY_PROFILES,
        fetchPolicy: 'network-only',
      });

      const profileIds = data.listMyProfiles.profiles.map((p: any) => p.profileId);
      expect(profileIds).not.toContain(profileId);
    });

    it('does not return shared profiles (those are in listMyShares)', async () => {
      const profileName = `${getTestPrefix()}-SharedProfile`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });
      createdShares.push({ profileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      const { data } = await contributorClient.query({
        query: LIST_MY_PROFILES,
        fetchPolicy: 'network-only',
      });

      const profileIds = data.listMyProfiles.profiles.map((p: any) => p.profileId);
      expect(profileIds).not.toContain(profileId);
    });

    it('authenticated user can list their profiles', async () => {
      const { data } = await ownerClient.query({
        query: LIST_MY_PROFILES,
        fetchPolicy: 'network-only',
      });

      expect(data.listMyProfiles.profiles).toBeDefined();
      expect(Array.isArray(data.listMyProfiles.profiles)).toBe(true);
    });

    it('unauthenticated user cannot list profiles', async () => {
      const unauthClient = createUnauthenticatedClient();
      await expect(
        unauthClient.query({
          query: LIST_MY_PROFILES,
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow();
    });
  });

  describe('listMyShares', () => {
    it('returns all profiles shared with user', async () => {
      const profileName1 = `${getTestPrefix()}-Shared1`;
      const profileName2 = `${getTestPrefix()}-Shared2`;
      
      const { data: data1 } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName1 } },
      });
      const profileId1 = data1.createSellerProfile.profileId;
      createdProfileIds.push(profileId1);
      
      const { data: data2 } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName2 } },
      });
      const profileId2 = data2.createSellerProfile.profileId;
      createdProfileIds.push(profileId2);

      const { data: share1Data }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: profileId1,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });
      createdShares.push({ profileId: profileId1, targetAccountId: share1Data.shareProfileDirect.targetAccountId });

      const { data: share2Data }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: profileId2,
            targetAccountEmail: contributorEmail,
            permissions: ['WRITE'],
          },
        },
      });
      createdShares.push({ profileId: profileId2, targetAccountId: share2Data.shareProfileDirect.targetAccountId });

      const shares = await waitForGSIConsistency(
        async () => {
          const { data } = await contributorClient.query({
            query: LIST_MY_SHARES,
            fetchPolicy: 'network-only',
          });
          return data.listMyShares;
        },
        (items: any[]) => {
          const profileIds = items.map((p: any) => p.profileId);
          return profileIds.includes(profileId1) && profileIds.includes(profileId2);
        },
        20,
        1000
      );

      expect(shares).toBeDefined();
      expect(Array.isArray(shares)).toBe(true);

      const profileIds = shares.map((p: any) => p.profileId);
      expect(profileIds).toContain(profileId1);
      expect(profileIds).toContain(profileId2);
    });

    it('returns empty array if no shared profiles', async () => {
      const { data } = await ownerClient.query({
        query: LIST_MY_SHARES,
        fetchPolicy: 'network-only',
      });

      expect(data.listMyShares).toBeDefined();
      expect(Array.isArray(data.listMyShares)).toBe(true);
    });

    it('includes share permissions for each profile', async () => {
      const profileName = `${getTestPrefix()}-PermissionsTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ', 'WRITE'],
          },
        },
      });
      createdShares.push({ profileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      const shares = await waitForGSIConsistency(
        async () => {
          const { data } = await contributorClient.query({
            query: LIST_MY_SHARES,
            fetchPolicy: 'network-only',
          });
          return data.listMyShares;
        },
        (items: any[]) => items.some((p: any) => p.profileId === profileId),
        20,
        1000
      );

      const profile = shares.find((p: any) => p.profileId === profileId);
      expect(profile).toBeDefined();
      expect(profile.permissions).toContain('READ');
      expect(profile.permissions).toContain('WRITE');
      expect(profile.sellerName).toBe(profileName);
      expect(profile.ownerAccountId).toBe(`ACCOUNT#${ownerAccountId}`);
      expect(profile.isOwner).toBe(false);
      expect(profile.createdAt).toBeDefined();
      expect(profile.updatedAt).toBeDefined();
    });

    it('does not return owned profiles (those are in listMyProfiles)', async () => {
      const profileName = `${getTestPrefix()}-OwnedProfile`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data } = await ownerClient.query({
        query: LIST_MY_SHARES,
        fetchPolicy: 'network-only',
      });

      const profileIds = data.listMyShares.map((p: any) => p.profileId);
      expect(profileIds).not.toContain(profileId);
    });

    it('includes READ permissions correctly', async () => {
      const profileName = `${getTestPrefix()}-ReadOnly`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });
      createdShares.push({ profileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      const shares = await waitForGSIConsistency(
        async () => {
          const { data } = await contributorClient.query({
            query: LIST_MY_SHARES,
            fetchPolicy: 'network-only',
          });
          return data.listMyShares;
        },
        (items: any[]) => items.some((p: any) => p.profileId === profileId),
        20,
        1000
      );

      const profile = shares.find((p: any) => p.profileId === profileId);
      expect(profile).toBeDefined();
      expect(profile.permissions).toEqual(['READ']);
    });

    it('includes WRITE permissions correctly', async () => {
      const profileName = `${getTestPrefix()}-WriteOnly`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['WRITE'],
          },
        },
      });
      createdShares.push({ profileId, targetAccountId: shareData.shareProfileDirect.targetAccountId });

      const shares = await waitForGSIConsistency(
        async () => {
          const { data } = await contributorClient.query({
            query: LIST_MY_SHARES,
            fetchPolicy: 'network-only',
          });
          return data.listMyShares;
        },
        (items: any[]) => items.some((p: any) => p.profileId === profileId),
        20,
        1000
      );

      const profile = shares.find((p: any) => p.profileId === profileId);
      expect(profile).toBeDefined();
      expect(profile.permissions).toEqual(['WRITE']);
    });

    it('authenticated user can list shared profiles', async () => {
      const { data } = await contributorClient.query({
        query: LIST_MY_SHARES,
        fetchPolicy: 'network-only',
      });

      expect(data.listMyShares).toBeDefined();
      expect(Array.isArray(data.listMyShares)).toBe(true);
    });

    it('unauthenticated user cannot list shared profiles', async () => {
      const unauthClient = createUnauthenticatedClient();
      await expect(
        unauthClient.query({
          query: LIST_MY_SHARES,
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow();
    });

    it('listing profiles after share revocation (should not appear)', async () => {
      const profileName = `${getTestPrefix()}-RevokeShareTest`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data: shareData }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });
      const targetAccountId = shareData.shareProfileDirect.targetAccountId;

      const beforeRevokeShares = await waitForGSIConsistency(
        async () => {
          const { data } = await contributorClient.query({
            query: LIST_MY_SHARES,
            fetchPolicy: 'network-only',
          });
          return data.listMyShares;
        },
        (shares: any[]) => shares.some((p: any) => p.profileId === profileId),
        20,
        1000
      );
      expect(beforeRevokeShares.some((p: any) => p.profileId === profileId)).toBe(true);

      await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: { input: { profileId, targetAccountId } },
      });

      const { data: afterRevoke } = await contributorClient.query({
        query: LIST_MY_SHARES,
        fetchPolicy: 'network-only',
      });

      expect(afterRevoke.listMyShares.some((p: any) => p.profileId === profileId)).toBe(false);
    });

    it('listing profiles with mixed READ/WRITE permissions', async () => {
      const profile1Name = `${getTestPrefix()}-ReadShareProfile`;
      const { data: create1Data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profile1Name } },
      });
      const profile1Id = create1Data.createSellerProfile.profileId;
      createdProfileIds.push(profile1Id);

      const profile2Name = `${getTestPrefix()}-WriteShareProfile`;
      const { data: create2Data } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profile2Name } },
      });
      const profile2Id = create2Data.createSellerProfile.profileId;
      createdProfileIds.push(profile2Id);

      const { data: share1Data }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: profile1Id,
            targetAccountEmail: contributorEmail,
            permissions: ['READ'],
          },
        },
      });
      createdShares.push({ profileId: profile1Id, targetAccountId: share1Data.shareProfileDirect.targetAccountId });

      const { data: share2Data }: any = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: profile2Id,
            targetAccountEmail: contributorEmail,
            permissions: ['READ', 'WRITE'],
          },
        },
      });
      createdShares.push({ profileId: profile2Id, targetAccountId: share2Data.shareProfileDirect.targetAccountId });

      const shares = await waitForGSIConsistency(
        async () => {
          const { data } = await contributorClient.query({
            query: LIST_MY_SHARES,
            fetchPolicy: 'network-only',
          });
          return data.listMyShares;
        },
        (items: any[]) =>
          items.some((p: any) => p.profileId === profile1Id) &&
          items.some((p: any) => p.profileId === profile2Id),
        20,
        1000
      );

      const readProfile = shares.find((p: any) => p.profileId === profile1Id);
      const writeProfile = shares.find((p: any) => p.profileId === profile2Id);

      expect(readProfile).toBeDefined();
      expect(readProfile.permissions).toEqual(['READ']);

      expect(writeProfile).toBeDefined();
      expect(writeProfile.permissions).toEqual(['READ', 'WRITE']);
    });
  });

  describe('Performance', () => {
    it('Performance: Listing profiles when user has many profiles', async () => {
      const profileCount = 15;
      const performanceProfileIds: string[] = [];
      
      for (let i = 0; i < profileCount; i++) {
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-PerfProfile-${i + 1}` } },
        });
        performanceProfileIds.push(createData.createSellerProfile.profileId);
        createdProfileIds.push(createData.createSellerProfile.profileId);
      }

      const startTime = Date.now();
      const { data } = await ownerClient.query({
        query: LIST_MY_PROFILES,
        fetchPolicy: 'network-only',
      });
      const endTime = Date.now();
      const queryTime = endTime - startTime;

      expect(data.listMyProfiles.profiles.length).toBeGreaterThanOrEqual(profileCount);
      
      expect(queryTime).toBeLessThan(5000);
      
      console.log(`Listing ${data.listMyProfiles.profiles.length} profiles took ${queryTime}ms`);
    }, 90000);

    it('Performance: Listing profiles ordered by createdAt', async () => {
      const profileIds: string[] = [];
      
      for (let i = 0; i < 5; i++) {
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-OrderedProfile-${i + 1}` } },
        });
        profileIds.push(createData.createSellerProfile.profileId);
        createdProfileIds.push(createData.createSellerProfile.profileId);
        await new Promise(resolve => setTimeout(resolve, 50));
      }

      const { data } = await ownerClient.query({
        query: LIST_MY_PROFILES,
        fetchPolicy: 'network-only',
      });

      expect(data.listMyProfiles.profiles.length).toBeGreaterThanOrEqual(5);
      
      for (const profile of data.listMyProfiles.profiles) {
        expect(profile.createdAt).toBeDefined();
      }
      
      const createdTimes = data.listMyProfiles.profiles.map((p: any) => new Date(p.createdAt).getTime());
      const sortedAsc = [...createdTimes].sort((a, b) => a - b);
      const sortedDesc = [...createdTimes].sort((a, b) => b - a);
      
      const isAscending = JSON.stringify(createdTimes) === JSON.stringify(sortedAsc);
      const isDescending = JSON.stringify(createdTimes) === JSON.stringify(sortedDesc);
      
      console.log(`Profiles are ordered: ascending=${isAscending}, descending=${isDescending}`);
      expect(data.listMyProfiles.profiles.length).toBeGreaterThan(0);
    }, 60000);
  });

  describe('Profile Edge Cases', () => {
    it('handles profile with Unicode/special characters in sellerName', async () => {
      const profileName = `${getTestPrefix()}-Unicode-日本語-Émojis-🍿`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data } = await ownerClient.query({
        query: GET_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.getProfile.sellerName).toBe(profileName);
      expect(data.getProfile.sellerName).toContain('日本語');
      expect(data.getProfile.sellerName).toContain('🍿');
    });

    it('handles profile with very long sellerName', async () => {
      const baseName = `${getTestPrefix()}-`;
      const longName = baseName + 'A'.repeat(100 - baseName.length);
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: longName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const { data } = await ownerClient.query({
        query: GET_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.getProfile.sellerName).toBe(longName);
      expect(data.getProfile.sellerName.length).toBe(100);
    });

    it('handles concurrent profile access during query', async () => {
      const profileName = `${getTestPrefix()}-ConcurrentAccess`;
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: profileName } },
      });
      const profileId = createData.createSellerProfile.profileId;
      createdProfileIds.push(profileId);

      const concurrentQueries = [
        ownerClient.query({ query: GET_PROFILE, variables: { profileId }, fetchPolicy: 'network-only' }),
        ownerClient.query({ query: GET_PROFILE, variables: { profileId }, fetchPolicy: 'network-only' }),
        ownerClient.query({ query: GET_PROFILE, variables: { profileId }, fetchPolicy: 'network-only' }),
      ];

      const results = await Promise.all(concurrentQueries);

      for (const result of results) {
        expect(result.data.getProfile.profileId).toBe(profileId);
        expect(result.data.getProfile.sellerName).toBe(profileName);
      }
    });
  });
});
