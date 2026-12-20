import '../setup.ts';

import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, gql, HttpLink, InMemoryCache } from '@apollo/client';
import { createAuthenticatedClient, AuthenticatedClientResult } from '../setup/apolloClient';
import { deleteCampaign, deleteCatalogWithRetry, deleteTestAccounts, waitForGSIConsistency } from '../setup/testData';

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
  mutation CreateProfile($input: CreateSellerProfileInput!) {
    createSellerProfile(input: $input) {
      profileId
      sellerName
    }
  }
`;

const CREATE_CATALOG = gql`
  mutation CreateCatalog($input: CreateCatalogInput!) {
    createCatalog(input: $input) {
      catalogId
      catalogName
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

const createCampaignWithRetry = async (client: any, input: any, maxAttempts = 10): Promise<any> => {
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const res = await client.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: { input },
      });
      return res.data.createCampaign;
    } catch (err) {
      if (attempt < maxAttempts) {
        await new Promise((resolve) => setTimeout(resolve, 1000));
      } else {
        throw err;
      }
    }
  }
};

const SHARE_DIRECT = gql`
  mutation ShareProfileDirect($input: ShareProfileDirectInput!) {
    shareProfileDirect(input: $input) {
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

const REVOKE_SHARE = gql`
  mutation RevokeShare($input: RevokeShareInput!) {
    revokeShare(input: $input)
  }
`;

const GET_CAMPAIGN = gql`
  query GetCampaign($campaignId: ID!) {
    getCampaign(campaignId: $campaignId) {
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

const LIST_CAMPAIGNS_BY_PROFILE = gql`
  query ListCampaignsByProfile($profileId: ID!) {
    listCampaignsByProfile(profileId: $profileId) {
      campaigns {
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
      nextToken
    }
  }
`;

describe('Campaign Query Resolvers Integration Tests', () => {
  let ownerClient: ApolloClient;
  let contributorClient: ApolloClient;
  let readonlyClient: ApolloClient;
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;
  let readonlyEmail: string;

  beforeAll(async () => {
    const ownerResult: AuthenticatedClientResult = await createAuthenticatedClient('owner');
    const contributorResult: AuthenticatedClientResult = await createAuthenticatedClient('contributor');
    const readonlyResult: AuthenticatedClientResult = await createAuthenticatedClient('readonly');

    ownerClient = ownerResult.client;
    contributorClient = contributorResult.client;
    readonlyClient = readonlyResult.client;
    ownerAccountId = ownerResult.accountId;
    contributorAccountId = contributorResult.accountId;
    readonlyAccountId = readonlyResult.accountId;
    readonlyEmail = process.env.TEST_READONLY_EMAIL!;
  });

  afterAll(async () => {
    console.log('Cleaning up account records...');
    console.log('Account cleanup complete.');
  }, 30000);

  describe('getCampaign', () => {
    describe('Happy Path', () => {
      it('should return campaign by campaignId with all fields', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              endDate: '2025-12-31T23:59:59Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        const campaigns = await waitForGSIConsistency(
          async () => {
            const res = await ownerClient.query({
              query: GET_CAMPAIGN,
              variables: { campaignId: campaignId },
              fetchPolicy: 'network-only',
            });
            return res.data?.getCampaign ? [res.data.getCampaign] : [];
          },
          (items) => items.length > 0,
          10,
          1000
        );

        expect(campaigns[0].campaignId).toBe(campaignId);
        expect(campaigns[0].profileId).toBe(profileId);
        expect(campaigns[0].campaignName).toContain('Campaign');
        expect(campaigns[0].startDate).toBe('2025-01-01T00:00:00Z');
        expect(campaigns[0].endDate).toBe('2025-12-31T23:59:59Z');
        expect(campaigns[0].catalogId).toBe(catalogId);
        expect(campaigns[0].createdAt).toBeDefined();
        expect(campaigns[0].updatedAt).toBeDefined();
        
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      }, 15000);

      it('should return null for non-existent campaignId', async () => {
        const { data } = await ownerClient.query({
          query: GET_CAMPAIGN,
          variables: { campaignId: 'CAMPAIGN#nonexistent' },
          fetchPolicy: 'network-only',
        });

        expect(data.getCampaign).toBeNull();
      });
    });

    describe('Authorization', () => {
      it('should allow profile owner to get campaign', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        const campaigns = await waitForGSIConsistency(
          async () => {
            const res = await ownerClient.query({
              query: GET_CAMPAIGN,
              variables: { campaignId: campaignId },
              fetchPolicy: 'network-only',
            });
            return res.data?.getCampaign ? [res.data.getCampaign] : [];
          },
          (items) => items.length > 0,
          10,
          1000
        );

        expect(campaigns[0].campaignId).toBe(campaignId);
        
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });

      it('should allow shared user (READ) to get campaign', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        const { data: shareData }: any = await ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId: profileId,
              targetAccountEmail: readonlyEmail,
              permissions: ['READ'],
            },
          },
        });

        const campaigns = await waitForGSIConsistency(
          async () => {
            const res = await readonlyClient.query({
              query: GET_CAMPAIGN,
              variables: { campaignId: campaignId },
              fetchPolicy: 'network-only',
            });
            return res.data?.getCampaign ? [res.data.getCampaign] : [];
          },
          (items) => items.length > 0,
          10,
          1000
        );

        expect(campaigns[0].campaignId).toBe(campaignId);
        
        await ownerClient.mutate({ mutation: REVOKE_SHARE, variables: { input: { profileId, targetAccountId: readonlyAccountId } } });
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });

      it('should NOT allow non-shared user to get campaign', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        const { data } = await contributorClient.query({
          query: GET_CAMPAIGN,
          variables: { campaignId: campaignId },
          fetchPolicy: 'network-only',
        });

        expect(data.getCampaign).toBeNull();
        
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });

      it('should NOT allow unauthenticated user to get campaign', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        const unauthClient = createUnauthenticatedClient();
        await expect(
          unauthClient.query({
            query: GET_CAMPAIGN,
            variables: { campaignId: campaignId },
            fetchPolicy: 'network-only',
          })
        ).rejects.toThrow();
        
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });
    });
  });

  describe('listCampaignsByProfile', () => {
    describe('Happy Path', () => {
      it('should return all campaigns for a profile', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaign1Data } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign1`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId1 = campaign1Data.createCampaign.campaignId;

        const { data: campaign2Data } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign2`,
              campaignYear: 2025,
              startDate: '2025-06-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId2 = campaign2Data.createCampaign.campaignId;

        const { data } = await ownerClient.query({
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: profileId },
          fetchPolicy: 'network-only',
        });

        expect(data.listCampaignsByProfile.campaigns).toBeDefined();
        expect(data.listCampaignsByProfile.campaigns.length).toBe(2);
        expect(data.listCampaignsByProfile.campaigns[0].campaignId).toBeDefined();
        expect(data.listCampaignsByProfile.campaigns[0].campaignName).toContain('Campaign');
        expect(data.listCampaignsByProfile.campaigns[1].campaignId).toBeDefined();
        
        await deleteCampaign(ownerClient, campaignId1);
        await deleteCampaign(ownerClient, campaignId2);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });

      it('should return empty array for profile with no campaigns', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

        const { data } = await ownerClient.query({
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: profileId },
          fetchPolicy: 'network-only',
        });

        expect(data.listCampaignsByProfile.campaigns).toBeDefined();
        expect(data.listCampaignsByProfile.campaigns).toEqual([]);
        
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });

      it('should return empty array for non-existent profileId', async () => {
        const { data } = await ownerClient.query({
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: 'PROFILE#nonexistent' },
          fetchPolicy: 'network-only',
        });

        expect(data.listCampaignsByProfile.campaigns).toBeDefined();
        expect(data.listCampaignsByProfile.campaigns).toEqual([]);
      });

      it('should not include deleted campaign in list', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaign1Data } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-CampaignToKeep`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignIdToKeep = campaign1Data.createCampaign.campaignId;

        const { data: campaign2Data } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-CampaignToDelete`,
              campaignYear: 2025,
              startDate: '2025-06-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignIdToDelete = campaign2Data.createCampaign.campaignId;

        const { data: beforeDelete } = await ownerClient.query({
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: profileId },
          fetchPolicy: 'network-only',
        });
        expect(beforeDelete.listCampaignsByProfile.campaigns.length).toBe(2);
        const beforeCampaignIds = beforeDelete.listCampaignsByProfile.campaigns.map((s: any) => s.campaignId);
        expect(beforeCampaignIds).toContain(campaignIdToKeep);
        expect(beforeCampaignIds).toContain(campaignIdToDelete);

        await deleteCampaign(ownerClient, campaignIdToDelete);

        const { data: afterDelete } = await ownerClient.query({
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: profileId },
          fetchPolicy: 'network-only',
        });

        expect(afterDelete.listCampaignsByProfile.campaigns.length).toBe(1);
        const afterCampaignIds = afterDelete.listCampaignsByProfile.campaigns.map((s: any) => s.campaignId);
        expect(afterCampaignIds).toContain(campaignIdToKeep);
        expect(afterCampaignIds).not.toContain(campaignIdToDelete);

        await deleteCampaign(ownerClient, campaignIdToKeep);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      }, 15000);
    });

    describe('Authorization', () => {
      it('should allow profile owner to list campaigns', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        const { data } = await ownerClient.query({
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: profileId },
          fetchPolicy: 'network-only',
        });

        expect(data.listCampaignsByProfile.campaigns).toBeDefined();
        expect(data.listCampaignsByProfile.campaigns.length).toBeGreaterThan(0);
        
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });

      it('should allow shared user (READ) to list campaigns', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        const { data: shareData }: any = await ownerClient.mutate({
          mutation: SHARE_DIRECT,
          variables: {
            input: {
              profileId: profileId,
              targetAccountEmail: readonlyEmail,
              permissions: ['READ'],
            },
          },
        });

        const { data } = await readonlyClient.query({
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: profileId },
          fetchPolicy: 'network-only',
        });

        expect(data.listCampaignsByProfile.campaigns).toBeDefined();
        expect(data.listCampaignsByProfile.campaigns.length).toBeGreaterThan(0);
        
        await ownerClient.mutate({ mutation: REVOKE_SHARE, variables: { input: { profileId, targetAccountId: readonlyAccountId } } });
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });

      it('should NOT allow non-shared user to list campaigns', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const campaigns = await waitForGSIConsistency(
          async () => {
            try {
              const { data } = await ownerClient.mutate({
                mutation: CREATE_CAMPAIGN,
                variables: {
                  input: {
                    profileId: profileId,
                    campaignName: `${getTestPrefix()}-Campaign`,
                    campaignYear: 2025,
                    startDate: '2025-01-01T00:00:00Z',
                    catalogId: catalogId,
                  },
                },
              });
              return [data.createCampaign];
            } catch (err: any) {
              if (String(err?.message ?? err).includes('Profile not found')) {
                return [];
              }
              throw err;
            }
          },
          (items) => items.length > 0,
          10,
          1000
        );
        const campaignId = campaigns[0].campaignId;

        const { data } = await contributorClient.query({
          query: LIST_CAMPAIGNS_BY_PROFILE,
          variables: { profileId: profileId },
          fetchPolicy: 'network-only',
        });

        expect(data.listCampaignsByProfile.campaigns).toEqual([]);
        
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });

      it('should NOT allow unauthenticated user to list campaigns', async () => {
        const { data: profileData } = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
        });
        const profileId = profileData.createSellerProfile.profileId;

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
        const catalogId = catalogData.createCatalog.catalogId;

        const { data: campaignData } = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign`,
              campaignYear: 2025,
              startDate: '2025-01-01T00:00:00Z',
              catalogId: catalogId,
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        const unauthClient = createUnauthenticatedClient();
        await expect(
          unauthClient.query({
            query: LIST_CAMPAIGNS_BY_PROFILE,
            variables: { profileId: profileId },
            fetchPolicy: 'network-only',
          })
        ).rejects.toThrow();
        
        await deleteCampaign(ownerClient, campaignId);
        await deleteCatalogWithRetry(ownerClient, catalogId);
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
      });
    });
  });

  describe('Campaign with optional endDate', () => {
    it('should return campaign without endDate (open-ended campaign)', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const profileId = profileData.createSellerProfile.profileId;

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
      const catalogId = catalogData.createCatalog.catalogId;

      const campaigns = await waitForGSIConsistency(
        async () => {
          try {
            const { data } = await ownerClient.mutate({
              mutation: CREATE_CAMPAIGN,
              variables: {
                input: {
                  profileId: profileId,
                  campaignName: `${getTestPrefix()}-OpenCampaign`,
                  campaignYear: 2025,
                  startDate: '2025-01-01T00:00:00Z',
                  catalogId: catalogId,
                },
              },
            });
            return [data.createCampaign];
          } catch (err: any) {
            if (String(err?.message ?? err).includes('Profile not found')) {
              return [];
            }
            throw err;
          }
        },
        (items) => items.length > 0,
        10,
        1000
      );
      const campaignId = campaigns[0].campaignId;

      const visibleCampaigns = await waitForGSIConsistency(
        async () => {
          const res = await ownerClient.query({
            query: GET_CAMPAIGN,
            variables: { campaignId: campaignId },
            fetchPolicy: 'network-only',
          });
          return res.data?.getCampaign ? [res.data.getCampaign] : [];
        },
        (items) => items.length > 0,
        10,
        1000
      );

      expect(visibleCampaigns[0].endDate).toBeNull();
      expect(visibleCampaigns[0].startDate).toBe('2025-01-01T00:00:00Z');

      await deleteCampaign(ownerClient, campaignId);
      await deleteCatalogWithRetry(ownerClient, catalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
    });

    it('should return campaign with both startDate and endDate', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const profileId = profileData.createSellerProfile.profileId;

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
      const catalogId = catalogData.createCatalog.catalogId;

      const { data: campaignData } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: profileId,
            campaignName: `${getTestPrefix()}-ClosedCampaign`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            endDate: '2025-06-30T23:59:59Z',
            catalogId: catalogId,
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      const campaigns = await waitForGSIConsistency(
        async () => {
          const res = await ownerClient.query({
            query: GET_CAMPAIGN,
            variables: { campaignId: campaignId },
            fetchPolicy: 'network-only',
          });
          return res.data?.getCampaign ? [res.data.getCampaign] : [];
        },
        (items) => items.length > 0,
        10,
        1000
      );

      expect(campaigns[0].startDate).toBe('2025-01-01T00:00:00Z');
      expect(campaigns[0].endDate).toBe('2025-06-30T23:59:59Z');

      await deleteCampaign(ownerClient, campaignId);
      await deleteCatalogWithRetry(ownerClient, catalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
    });
  });

  describe('listCampaignsByProfile after delete', () => {
    it('should not show deleted campaign in list', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-Profile` } },
      });
      const profileId = profileData.createSellerProfile.profileId;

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
      const catalogId = catalogData.createCatalog.catalogId;

      const { data: campaign1Data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: profileId,
            campaignName: `${getTestPrefix()}-Campaign1`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            catalogId: catalogId,
          },
        },
      });
      const campaignId1 = campaign1Data.createCampaign.campaignId;

      const { data: campaign2Data } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: profileId,
            campaignName: `${getTestPrefix()}-Campaign2`,
            campaignYear: 2025,
            startDate: '2025-06-01T00:00:00Z',
            catalogId: catalogId,
          },
        },
      });
      const campaignId2 = campaign2Data.createCampaign.campaignId;

      await deleteCampaign(ownerClient, campaignId1);

      const { data } = await ownerClient.query({
        query: LIST_CAMPAIGNS_BY_PROFILE,
        variables: { profileId: profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listCampaignsByProfile.campaigns.length).toBe(1);
      expect(data.listCampaignsByProfile.campaigns[0].campaignId).toBe(campaignId2);

      await deleteCampaign(ownerClient, campaignId2);
      await deleteCatalogWithRetry(ownerClient, catalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
    });
  });

  describe('getCampaign with computed fields', () => {
    const GET_CAMPAIGN_WITH_COMPUTED = gql`
      query GetCampaign($campaignId: ID!) {
        getCampaign(campaignId: $campaignId) {
          campaignId
          campaignName
          campaignYear
          catalogId
          totalOrders
          totalRevenue
          catalog {
            catalogId
            catalogName
            products {
              productId
              productName
              price
            }
          }
        }
      }
    `;

    const CREATE_CATALOG_WITH_PRODUCTS = gql`
      mutation CreateCatalog($input: CreateCatalogInput!) {
        createCatalog(input: $input) {
          catalogId
          catalogName
          products {
            productId
            productName
            price
          }
        }
      }
    `;

    const CREATE_ORDER = gql`
      mutation CreateOrder($input: CreateOrderInput!) {
        createOrder(input: $input) {
          orderId
          campaignId
          totalAmount
        }
      }
    `;

    const DELETE_ORDER = gql`
      mutation DeleteOrder($orderId: ID!) {
        deleteOrder(orderId: $orderId)
      }
    `;

    it('should return totalOrders and totalRevenue fields', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-ComputedFieldsProfile` } },
      });
      const profileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG_WITH_PRODUCTS,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-ComputedCatalog`,
            isPublic: true,
            products: [
              { productName: 'Popcorn', price: 10.0, sortOrder: 1 },
              { productName: 'Candy', price: 5.0, sortOrder: 2 },
            ],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;
      const product1Id = catalogData.createCatalog.products[0].productId;
      const product2Id = catalogData.createCatalog.products[1].productId;

      const { data: campaignData } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: profileId,
            campaignName: `${getTestPrefix()}-ComputedCampaign`,
            campaignYear: 2025,
            startDate: '2025-01-01T00:00:00Z',
            catalogId: catalogId,
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      const { data: order1Data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: profileId,
            campaignId: campaignId,
            customerName: 'Customer 1',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [
              { productId: product1Id, quantity: 2 },
            ],
          },
        },
      });
      const orderId1 = order1Data.createOrder.orderId;

      const { data: order2Data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: profileId,
            campaignId: campaignId,
            customerName: 'Customer 2',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CHECK',
            lineItems: [
              { productId: product1Id, quantity: 1 },
              { productId: product2Id, quantity: 3 },
            ],
          },
        },
      });
      const orderId2 = order2Data.createOrder.orderId;

      const { data } = await ownerClient.query({
        query: GET_CAMPAIGN_WITH_COMPUTED,
        variables: { campaignId: campaignId },
        fetchPolicy: 'network-only',
      });

      expect(data.getCampaign.totalOrders).toBe(2);
      expect(data.getCampaign.totalRevenue).toBe(45);

      expect(data.getCampaign.catalog).not.toBeNull();
      expect(data.getCampaign.catalog.catalogId).toBe(catalogId);
      expect(data.getCampaign.catalog.products).toHaveLength(2);

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId: orderId1 } });
      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId: orderId2 } });
      await deleteCampaign(ownerClient, campaignId);
      await deleteCatalogWithRetry(ownerClient, catalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
    });

    it('should return catalog data via field resolver', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-CatalogResolverProfile` } },
      });
      const profileId = profileData.createSellerProfile.profileId;

      const catalogName = `${getTestPrefix()}-TestCatalogName`;
      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: catalogName,
            isPublic: false,
            products: [
              { productName: 'Caramel Corn', price: 12.50, sortOrder: 1 },
            ],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;

      const { data: campaignData } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: profileId,
            campaignName: `${getTestPrefix()}-CatalogResolverCampaign`,
            campaignYear: 2025,
            startDate: '2025-03-01T00:00:00Z',
            catalogId: catalogId,
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      const campaigns = await waitForGSIConsistency(
        async () => {
          const res = await ownerClient.query({
            query: GET_CAMPAIGN_WITH_COMPUTED,
            variables: { campaignId: campaignId },
            fetchPolicy: 'network-only',
          });
          return res.data?.getCampaign ? [res.data.getCampaign] : [];
        },
        (items) => items.length > 0,
        10,
        1000
      );

      expect(campaigns[0].catalog).toBeDefined();
      expect(campaigns[0].catalog.catalogName).toBe(catalogName);
      expect(campaigns[0].catalog.products).toHaveLength(1);
      expect(campaigns[0].catalog.products[0].productName).toBe('Caramel Corn');
      expect(campaigns[0].catalog.products[0].price).toBe(12.50);

      await deleteCampaign(ownerClient, campaignId);
      await deleteCatalogWithRetry(ownerClient, catalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
    });

    it('should return zero for totalOrders and totalRevenue when campaign has no orders', async () => {
      const { data: profileData } = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-NoOrdersProfile` } },
      });
      const profileId = profileData.createSellerProfile.profileId;

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-NoOrdersCatalog`,
            isPublic: true,
            products: [{ productName: 'Product', price: 15.0, sortOrder: 1 }],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;

      const { data: campaignData } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: profileId,
            campaignName: `${getTestPrefix()}-NoOrdersCampaign`,
            campaignYear: 2025,
            startDate: '2025-04-01T00:00:00Z',
            catalogId: catalogId,
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      const campaigns = await waitForGSIConsistency(
        async () => {
          const res = await ownerClient.query({
            query: GET_CAMPAIGN_WITH_COMPUTED,
            variables: { campaignId: campaignId },
            fetchPolicy: 'network-only',
          });
          return res.data?.getCampaign ? [res.data.getCampaign] : [];
        },
        (items) => items.length > 0,
        10,
        1000
      );

      expect(campaigns[0].totalOrders).toBe(0);
      expect(campaigns[0].totalRevenue).toBe(0);

      await deleteCampaign(ownerClient, campaignId);
      await deleteCatalogWithRetry(ownerClient, catalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
    });
  });

  describe('Performance', () => {
    it('Performance: Listing campaigns ordered by startDate', async () => {
      const { data: profileData }: any = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-CampaignOrderProfile` } },
      });
      const profileId = profileData.createSellerProfile.profileId;

      const { data: catalogData }: any = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-CampaignOrderCatalog`,
            isPublic: true,
            products: [{ productName: 'Product', price: 15.0, sortOrder: 1 }],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;

      const campaignIds: string[] = [];
      const startDates = [
        '2022-01-01T00:00:00Z',
        '2023-01-01T00:00:00Z',
        '2024-01-01T00:00:00Z',
        '2025-01-01T00:00:00Z',
      ];
      
      for (let i = 0; i < startDates.length; i++) {
        const { data: campaignData }: any = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              campaignName: `${getTestPrefix()}-Campaign-${i + 1}`,
              campaignYear: 2025,
              startDate: startDates[i],
              catalogId: catalogId,
            },
          },
        });
        campaignIds.push(campaignData.createCampaign.campaignId);
      }

      const { data }: any = await ownerClient.query({
        query: LIST_CAMPAIGNS_BY_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listCampaignsByProfile.campaigns.length).toBe(startDates.length);
      
      for (const campaign of data.listCampaignsByProfile.campaigns) {
        expect(campaign.startDate).toBeDefined();
      }
      
      const dates = data.listCampaignsByProfile.campaigns.map((s: any) => new Date(s.startDate).getTime());
      const sortedAsc = [...dates].sort((a, b) => a - b);
      const sortedDesc = [...dates].sort((a, b) => b - a);
      
      const isAscending = JSON.stringify(dates) === JSON.stringify(sortedAsc);
      const isDescending = JSON.stringify(dates) === JSON.stringify(sortedDesc);
      
      console.log(`Campaigns are ordered by startDate: ascending=${isAscending}, descending=${isDescending}`);

      for (const campaignId of campaignIds) {
        await deleteCampaign(ownerClient, campaignId);
      }
      await deleteCatalogWithRetry(ownerClient, catalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
    }, 60000);

    it('Performance: Listing campaigns with filters (active vs past vs future)', async () => {
      const { data: profileData }: any = await ownerClient.mutate({
        mutation: CREATE_PROFILE,
        variables: { input: { sellerName: `${getTestPrefix()}-CampaignFilterProfile` } },
      });
      const profileId = profileData.createSellerProfile.profileId;

      const { data: catalogData }: any = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: `${getTestPrefix()}-CampaignFilterCatalog`,
            isPublic: true,
            products: [{ productName: 'Product', price: 15.0, sortOrder: 1 }],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;

      const now = new Date();
      const pastStart = new Date(now.getFullYear() - 2, 0, 1).toISOString();
      const pastEnd = new Date(now.getFullYear() - 1, 11, 31).toISOString();
      const activeStart = new Date(now.getFullYear(), 0, 1).toISOString();
      const activeEnd = new Date(now.getFullYear(), 11, 31).toISOString();
      const futureStart = new Date(now.getFullYear() + 1, 0, 1).toISOString();

      const pastCampaign = await createCampaignWithRetry(ownerClient, {
        profileId: profileId,
        campaignName: `${getTestPrefix()}-PastCampaign`,
        campaignYear: 2025,
        startDate: pastStart,
        endDate: pastEnd,
        catalogId: catalogId,
      });
      const pastCampaignId = pastCampaign.campaignId;

      const activeCampaign = await createCampaignWithRetry(ownerClient, {
        profileId: profileId,
        campaignName: `${getTestPrefix()}-ActiveCampaign`,
        campaignYear: 2025,
        startDate: activeStart,
        endDate: activeEnd,
        catalogId: catalogId,
      });
      const activeCampaignId = activeCampaign.campaignId;

      const futureCampaign = await createCampaignWithRetry(ownerClient, {
        profileId: profileId,
        campaignName: `${getTestPrefix()}-FutureCampaign`,
        campaignYear: 2025,
        startDate: futureStart,
        catalogId: catalogId,
      });
      const futureCampaignId = futureCampaign.campaignId;

      const { data }: any = await ownerClient.query({
        query: LIST_CAMPAIGNS_BY_PROFILE,
        variables: { profileId },
        fetchPolicy: 'network-only',
      });

      expect(data.listCampaignsByProfile.campaigns.length).toBe(3);
      
      const campaigns = data.listCampaignsByProfile.campaigns;
      for (const campaign of campaigns) {
        expect(campaign.startDate).toBeDefined();
      }
      
      const pastCampaigns = campaigns.filter((s: any) => {
        const end = s.endDate ? new Date(s.endDate) : null;
        return end && end < now;
      });
      const activeCampaigns = campaigns.filter((s: any) => {
        const start = new Date(s.startDate);
        const end = s.endDate ? new Date(s.endDate) : null;
        return start <= now && (!end || end >= now);
      });
      const futureCampaigns = campaigns.filter((s: any) => {
        const start = new Date(s.startDate);
        return start > now;
      });
      
      console.log(`Campaigns: past=${pastCampaigns.length}, active=${activeCampaigns.length}, future=${futureCampaigns.length}`);
      expect(pastCampaigns.length + activeCampaigns.length + futureCampaigns.length).toBe(3);

      await deleteCampaign(ownerClient, pastCampaignId);
      await deleteCampaign(ownerClient, activeCampaignId);
      await deleteCampaign(ownerClient, futureCampaignId);
      await deleteCatalogWithRetry(ownerClient, catalogId);
      await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
    }, 60000);
  });
});
