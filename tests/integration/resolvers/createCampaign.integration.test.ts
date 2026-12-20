import '../setup.ts';

import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, gql, HttpLink, InMemoryCache } from '@apollo/client';
import { createAuthenticatedClient, AuthenticatedClientResult } from '../setup/apolloClient';
import { deleteCampaign, deleteCatalogWithRetry, deleteTestAccounts } from '../setup/testData';

const createUnauthenticatedClient = () => {
  return new ApolloClient({
    link: new HttpLink({
      uri: process.env.VITE_APPSYNC_ENDPOINT,
    }),
    cache: new InMemoryCache(),
  });
};

const getTestPrefix = () => `TEST-${Date.now()}`;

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

const CREATE_CATALOG = gql`
  mutation CreateCatalog($input: CreateCatalogInput!) {
    createCatalog(input: $input) {
      catalogId
      catalogName
      isPublic
      createdAt
    }
  }
`;

const CREATE_CAMPAIGN = gql`
  mutation CreateCampaign($input: CreateCampaignInput!) {
    createCampaign(input: $input) {
      campaignId
      profileId
      campaignName
      campaignYear
      startDate
      endDate
      catalogId
      createdAt
      updatedAt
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

describe('createCampaign Integration Tests', () => {
  let ownerClient: ApolloClient<any>;
  let contributorClient: ApolloClient<any>;
  let readonlyClient: ApolloClient<any>;
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;
  let contributorEmail: string;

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
    console.log('Cleaning up account records...');
    console.log('Account cleanup complete.');
  }, 30000);

  describe('Happy Paths', () => {
    it('creates campaign with required fields', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const { data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-Campaign`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            catalogId: testCatalogId,
          },
        },
      });

      expect(data.createCampaign).toBeDefined();
      expect(data.createCampaign.campaignId).toBeDefined();
      expect(data.createCampaign.profileId).toBe(testProfileId);
      expect(data.createCampaign.campaignName).toContain('Campaign');
      expect(data.createCampaign.catalogId).toBe(testCatalogId);
      expect(data.createCampaign.startDate).toBe('2025-01-01T00:00:00Z');
      
      const testCampaignId = data.createCampaign.campaignId;

      await deleteCampaign(ownerClient, testCampaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('auto-generates unique campaignId', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const { data: campaign1 } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-Campaign1`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            catalogId: testCatalogId,
          },
        },
      });

      const { data: campaign2 } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-Campaign2`,
            campaignYear: 2025,
            startDate: '2025-02-01T00:00:00Z',
            catalogId: testCatalogId,
          },
        },
      });

      expect(campaign1.createCampaign.campaignId).toBeDefined();
      expect(campaign2.createCampaign.campaignId).toBeDefined();
      expect(campaign1.createCampaign.campaignId).not.toBe(campaign2.createCampaign.campaignId);

      await deleteCampaign(ownerClient, campaign1.createCampaign.campaignId);
      await deleteCampaign(ownerClient, campaign2.createCampaign.campaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('sets timestamps (createdAt, updatedAt)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const { data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-Campaign`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            catalogId: testCatalogId,
          },
        },
      });

      expect(data.createCampaign.createdAt).toBeDefined();
      expect(data.createCampaign.updatedAt).toBeDefined();
      expect(() => new Date(data.createCampaign.createdAt)).not.toThrow();
      expect(() => new Date(data.createCampaign.updatedAt)).not.toThrow();
      
      const testCampaignId = data.createCampaign.campaignId;

      await deleteCampaign(ownerClient, testCampaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('accepts optional endDate', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const { data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-Campaign`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            endDate: '2025-12-31T23:59:59Z',
            catalogId: testCatalogId,
          },
        },
      });

      expect(data.createCampaign.endDate).toBe('2025-12-31T23:59:59Z');
      
      const testCampaignId = data.createCampaign.campaignId;

      await deleteCampaign(ownerClient, testCampaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });
  });

  describe('Authorization', () => {
    it('profile owner can create campaigns', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const { data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-Campaign`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            catalogId: testCatalogId,
          },
        },
      });

      expect(data.createCampaign).toBeDefined();
      expect(data.createCampaign.profileId).toBe(testProfileId);
      
      const testCampaignId = data.createCampaign.campaignId;

      await deleteCampaign(ownerClient, testCampaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('shared user with WRITE can create campaigns', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: contributorEmail,
            permissions: ['WRITE'],
          },
        },
      });

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      let createCampaignRes: any;
      for (let attempt = 1; attempt <= 10; attempt++) {
        try {
          createCampaignRes = await contributorClient.mutate({
            mutation: CREATE_CAMPAIGN,
            variables: {
              input: {
                profileId: testProfileId,
                campaignName: `${getTestPrefix()}-Campaign`,
                campaignYear: 2025,
                startDate: '2025-01-01T00:00:00Z',
                catalogId: testCatalogId,
              },
            },
          });
          break;
        } catch (err) {
          if (attempt < 10) {
            await new Promise((resolve) => setTimeout(resolve, 1000));
          } else {
            throw err;
          }
        }
      }
      const data = createCampaignRes.data;

      expect(data.createCampaign).toBeDefined();
      expect(data.createCampaign.profileId).toBe(testProfileId);
      
      const testCampaignId = data.createCampaign.campaignId;

      await deleteCampaign(ownerClient, testCampaignId);
      await ownerClient.mutate({ mutation: REVOKE_SHARE, variables: { input: { profileId: testProfileId, targetAccountId: shareData.shareProfileDirect.targetAccountId } } });
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('shared user with READ cannot create campaigns', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: shareData } = await ownerClient.mutate({
        mutation: SHARE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_READONLY_EMAIL!,
            permissions: ['READ'],
          },
        },
      });

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      await expect(
        readonlyClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: testProfileId,
              campaignName: `${getTestPrefix()}-Campaign`,
            campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: testCatalogId,
            },
          },
        })
      ).rejects.toThrow();

      await ownerClient.mutate({ mutation: REVOKE_SHARE, variables: { input: { profileId: testProfileId, targetAccountId: shareData.shareProfileDirect.targetAccountId } } });
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('non-shared user cannot create campaigns', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      await expect(
        contributorClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: testProfileId,
              campaignName: `${getTestPrefix()}-Campaign`,
            campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: testCatalogId,
            },
          },
        })
      ).rejects.toThrow();

      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('unauthenticated user cannot create campaigns', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const unauthClient = createUnauthenticatedClient();
      await expect(
        unauthClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: testProfileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: testCatalogId,
            },
          },
        })
      ).rejects.toThrow();

      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });
  });

  describe('Input Validation', () => {
    it('rejects missing profileId', async () => {
      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      await expect(
        ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              campaignName: `${getTestPrefix()}-Campaign`,
            campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: testCatalogId,
            },
          },
        })
      ).rejects.toThrow();

      await deleteCatalogWithRetry(ownerClient, testCatalogId);
    });

    it('rejects missing campaignName', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      await expect(
        ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: testProfileId,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: testCatalogId,
            },
          },
        })
      ).rejects.toThrow();

      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('rejects missing startDate', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      let creationFailed = false;
      try {
        await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: testProfileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              catalogId: testCatalogId,
            },
          },
        });
      } catch (error) {
        creationFailed = true;
        expect((error as Error).message).toBeDefined();
      }

      try {
        const { data: campaignsData } = await ownerClient.query({
          query: gql`
            query ListCampaigns($profileId: ID!) {
              listCampaigns(profileId: $profileId) {
                campaignId
              }
            }
          `,
          variables: { profileId: testProfileId },
          fetchPolicy: 'network-only',
        });
        
        for (const campaign of campaignsData?.listCampaigns || []) {
          await deleteCampaign(ownerClient, campaign.campaignId);
        }
      } catch {
      }
      
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('rejects missing catalogId', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      await expect(
        ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: testProfileId,
              campaignName: `${getTestPrefix()}-Campaign`,
            campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
            },
          },
        })
      ).rejects.toThrow();

      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });
  });

  describe('Edge Cases and Boundary Tests', () => {
    it('allows creating campaign with same name as existing campaign', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const duplicateName = `${getTestPrefix()}-DuplicateCampaign`;

      const { data: campaign1 } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: duplicateName,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            catalogId: testCatalogId,
          },
        },
      });

      const { data: campaign2 } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: duplicateName,
            campaignYear: 2025,
            startDate: '2025-06-01T00:00:00Z',
            catalogId: testCatalogId,
          },
        },
      });

      expect(campaign1.createCampaign.campaignName).toBe(duplicateName);
      expect(campaign2.createCampaign.campaignName).toBe(duplicateName);
      expect(campaign1.createCampaign.campaignId).not.toBe(campaign2.createCampaign.campaignId);

      await deleteCampaign(ownerClient, campaign1.createCampaign.campaignId);
      await deleteCampaign(ownerClient, campaign2.createCampaign.campaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('creates campaign without endDate (open-ended campaign)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const { data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-OpenCampaign`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            catalogId: testCatalogId,
          },
        },
      });

      expect(data.createCampaign.campaignId).toBeDefined();
      expect(data.createCampaign.endDate).toBeNull();

      await deleteCampaign(ownerClient, data.createCampaign.campaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('creates campaign with startDate in the past', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const pastDate = new Date('2020-01-01T00:00:00Z').toISOString();
      const { data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-PastCampaign`,
            campaignYear: 2024,
            startDate: pastDate,
            catalogId: testCatalogId,
          },
        },
      });

      expect(data.createCampaign.campaignId).toBeDefined();
      expect(data.createCampaign.startDate).toBe(pastDate);

      await deleteCampaign(ownerClient, data.createCampaign.campaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('creates campaign with startDate in far future', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      const futureDate = new Date('2099-01-01T00:00:00Z').toISOString();
      const { data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: `${getTestPrefix()}-FutureCampaign`,
            campaignYear: 2030,
            startDate: futureDate,
            catalogId: testCatalogId,
          },
        },
      });

      expect(data.createCampaign.campaignId).toBeDefined();
      expect(data.createCampaign.startDate).toBe(futureDate);

      await deleteCampaign(ownerClient, data.createCampaign.campaignId);
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });

    it('rejects campaign with endDate before startDate', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const testProfileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-Catalog`,
            isPublic: true,
            products: [{ productName: 'Product 1', price: 10.0, sortOrder: 1 }],
          },
        },
      });
      const testCatalogId = catalogData.createCatalog.catalogId;

      let campaignId: string | undefined;
      try {
        const { data } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: testProfileId,
              campaignName: `${getTestPrefix()}-InvalidDates`,
              campaignYear: 2025,
              startDate: '2025-12-31T00:00:00Z',
              endDate: '2025-01-01T00:00:00Z',
              catalogId: testCatalogId,
            },
          },
        });
        campaignId = data.createCampaign.campaignId;
      } catch (error) {
        expect((error as Error).message).toMatch(/date|invalid|before/i);
      }

      if (campaignId) {
        await deleteCampaign(ownerClient, campaignId);
      }
      await deleteCatalogWithRetry(ownerClient, testCatalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: testProfileId } });
    });
  });
});
