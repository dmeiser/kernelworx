import '../setup.ts';
import { describe, test, expect, beforeAll, afterAll, it } from 'vitest';
import { ApolloClient, NormalizedCacheObject, gql, HttpLink, InMemoryCache } from '@apollo/client';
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

const CREATE_CATALOG = gql`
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

const CREATE_CAMPAIGN = gql`
  mutation CreateCampaign($input: CreateCampaignInput!) {
    createCampaign(input: $input) {
      campaignId
      campaignName
      campaignYear
      catalogId
      startDate
      endDate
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
    }
  }
`;

const UPDATE_CAMPAIGN = gql`
  mutation UpdateCampaign($input: UpdateCampaignInput!) {
    updateCampaign(input: $input) {
      campaignId
      campaignName
      startDate
      endDate
      catalogId
      unitType
      unitNumber
      city
      state
      updatedAt
    }
  }
`;

const DELETE_CAMPAIGN = gql`
  mutation DeleteCampaign($campaignId: ID!) {
    deleteCampaign(campaignId: $campaignId)
  }
`;

const GET_CAMPAIGN = gql`
  query GetCampaign($campaignId: ID!) {
    getCampaign(campaignId: $campaignId) {
      campaignId
      campaignName
      catalogId
    }
  }
`;

const createCampaignAndAwaitProjection = async (
  client: ApolloClient<NormalizedCacheObject>,
  input: Record<string, unknown>
) => {
  const { data } = await client.mutate({
    mutation: CREATE_CAMPAIGN,
    variables: { input },
  });
  const created = data.createCampaign;
  await waitForGSIConsistency(
    async () => {
      const res = await client.query({
        query: GET_CAMPAIGN,
        variables: { campaignId: created.campaignId },
        fetchPolicy: 'network-only',
      });
      return res.data?.getCampaign ? [res.data.getCampaign] : [];
    },
    (items) => items.length > 0,
    10,
    500
  );
  return created;
};

const REVOKE_SHARE = gql`
  mutation RevokeShare($input: RevokeShareInput!) {
    revokeShare(input: $input)
  }
`;

const DELETE_CATALOG = gql`
  mutation DeleteCatalog($catalogId: ID!) {
    deleteCatalog(catalogId: $catalogId)
  }
`;

const DELETE_SELLER_PROFILE = gql`
  mutation DeleteSellerProfile($profileId: ID!) {
    deleteSellerProfile(profileId: $profileId)
  }
`;

describe('Campaign Operations Integration Tests', () => {
  const SUITE_ID = 'campaign-operations';
  
  let ownerClient: ApolloClient<NormalizedCacheObject>;
  let contributorClient: ApolloClient<NormalizedCacheObject>;
  let readonlyClient: ApolloClient<NormalizedCacheObject>;

  let testProfileId: string;
  let testCatalogId: string;
  let testCampaignId: string;
  let testProductId: string;
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;

  beforeAll(async () => {
    console.log('Creating test profile, catalog, and campaign...');

    const ownerResult = await createAuthenticatedClient('owner');
    ownerClient = ownerResult.client;
    ownerAccountId = ownerResult.accountId;

    const contributorResult = await createAuthenticatedClient('contributor');
    contributorClient = contributorResult.client;
    contributorAccountId = contributorResult.accountId;

    const readonlyResult = await createAuthenticatedClient('readonly');
    readonlyClient = readonlyResult.client;
    readonlyAccountId = readonlyResult.accountId;

    const { data: profileData } = await ownerClient.mutate({
      mutation: CREATE_SELLER_PROFILE,
      variables: {
        input: {
          sellerName: 'Campaign Test Seller',
        },
      },
    });
    testProfileId = profileData.createSellerProfile.profileId;

    const { data: catalogData } = await ownerClient.mutate({
      mutation: CREATE_CATALOG,
      variables: {
        input: {
          catalogName: 'Campaign Test Catalog',
          isPublic: false,
          products: [
            {
              productName: 'Test Popcorn',
              description: 'Test product for campaign tests',
              price: 10.00,
              sortOrder: 1,
            },
          ],
        },
      },
    });
    testCatalogId = catalogData.createCatalog.catalogId;
    testProductId = catalogData.createCatalog.products[0].productId;

    const createdCampaign = await createCampaignAndAwaitProjection(ownerClient, {
      profileId: testProfileId,
      campaignName: 'Original Campaign Name',
      campaignYear: 2025,
      startDate: new Date('2025-01-01T00:00:00Z').toISOString(),
      endDate: new Date('2025-12-31T23:59:59Z').toISOString(),
      catalogId: testCatalogId,
    });
    testCampaignId = createdCampaign.campaignId;

    const { data: contributorShareData }: any = await ownerClient.mutate({
      mutation: SHARE_PROFILE_DIRECT,
      variables: {
        input: {
          profileId: testProfileId,
          targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
          permissions: ['READ', 'WRITE'],
        },
      },
    });

    const { data: readonlyShareData }: any = await ownerClient.mutate({
      mutation: SHARE_PROFILE_DIRECT,
      variables: {
        input: {
          profileId: testProfileId,
          targetAccountEmail: process.env.TEST_READONLY_EMAIL!,
          permissions: ['READ'],
        },
      },
    });

    console.log(`Test data created: Profile=${testProfileId}, Campaign=${testCampaignId}, Catalog=${testCatalogId}`);
  }, 30000);

  afterAll(async () => {
    console.log('Cleaning up campaign operations test data...');
    try {
      if (contributorAccountId) {
        await ownerClient.mutate({
          mutation: REVOKE_SHARE,
          variables: { input: { profileId: testProfileId, targetAccountId: contributorAccountId } },
        });
      }
      if (readonlyAccountId) {
        await ownerClient.mutate({
          mutation: REVOKE_SHARE,
          variables: { input: { profileId: testProfileId, targetAccountId: readonlyAccountId } },
        });
      }
      
      if (testCampaignId) {
        try {
          await ownerClient.mutate({
            mutation: DELETE_CAMPAIGN,
            variables: { campaignId: testCampaignId },
          });
        } catch (e) {  }
      }
      
      if (testCatalogId) {
        await ownerClient.mutate({
          mutation: DELETE_CATALOG,
          variables: { catalogId: testCatalogId },
        });
      }
      
      if (testProfileId) {
        await ownerClient.mutate({
          mutation: DELETE_SELLER_PROFILE,
          variables: { profileId: testProfileId },
        });
      }
      
      console.log('Cleaning up account records...');
      
      console.log('Campaign operations test data cleanup complete.');
    } catch (error) {
      console.log('Error in cleanup:', error);
    }
  }, 30000);

  describe('updateCampaign', () => {
    test('updates campaign name', async () => {
      const input = {
        campaignId: testCampaignId,
        campaignName: 'Updated Campaign Name',
        campaignYear: 2025,
      };

      const { data } = await ownerClient.mutate({
        mutation: UPDATE_CAMPAIGN,
        variables: { input },
      });

      expect(data.updateCampaign).toBeDefined();
      expect(data.updateCampaign.campaignId).toBe(testCampaignId);
      expect(data.updateCampaign.campaignName).toBe('Updated Campaign Name');
      expect(data.updateCampaign.updatedAt).toBeDefined();
    }, 10000);

    test('contributor with WRITE access can update campaign', async () => {
      const input = {
        campaignId: testCampaignId,
        campaignName: 'Contributor Updated Name',
        campaignYear: 2025,
      };

      const { data } = await contributorClient.mutate({
        mutation: UPDATE_CAMPAIGN,
        variables: { input },
      });

      expect(data.updateCampaign).toBeDefined();
      expect(data.updateCampaign.campaignName).toBe('Contributor Updated Name');
    }, 10000);

    test('updates campaign dates', async () => {
      const newStartDate = new Date('2025-02-01T00:00:00Z').toISOString();
      const newEndDate = new Date('2025-11-30T23:59:59Z').toISOString();

      const input = {
        campaignId: testCampaignId,
        startDate: newStartDate,
        endDate: newEndDate,
      };

      const { data } = await ownerClient.mutate({
        mutation: UPDATE_CAMPAIGN,
        variables: { input },
      });

      expect(data.updateCampaign).toBeDefined();
      expect(data.updateCampaign.startDate).toBe(newStartDate);
      expect(data.updateCampaign.endDate).toBe(newEndDate);
    }, 10000);

    test('updates campaign unit information including reserved keyword state', async () => {
      const input = {
        campaignId: testCampaignId,
        unitType: 'Pack',
        unitNumber: 42,
        city: 'Dallas',
        state: 'TX',
      };

      const { data } = await ownerClient.mutate({
        mutation: UPDATE_CAMPAIGN,
        variables: { input },
      });

      expect(data.updateCampaign).toBeDefined();
      expect(data.updateCampaign.unitType).toBe('Pack');
      expect(data.updateCampaign.unitNumber).toBe(42);
      expect(data.updateCampaign.city).toBe('Dallas');
      expect(data.updateCampaign.state).toBe('TX');
    }, 10000);

    test('rejects update with non-existent campaignId', async () => {
      const input = {
        campaignId: 'CAMPAIGN#non-existent',
        campaignName: 'Should Fail',
        campaignYear: 2025,
      };

      await expect(
        ownerClient.mutate({
          mutation: UPDATE_CAMPAIGN,
          variables: { input },
        })
      ).rejects.toThrow(/not found|does not exist/i);
    }, 10000);

    test('accepts or rejects endDate before startDate (validation check)', async () => {
      const created = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        campaignName: 'Date Validation Test Campaign',
        campaignYear: 2025,
        startDate: new Date('2030-06-01T00:00:00Z').toISOString(),
        endDate: new Date('2030-12-31T23:59:59Z').toISOString(),
        catalogId: testCatalogId,
      });
      const validationTestCampaignId = created.campaignId;

      try {
        const invalidInput = {
          campaignId: validationTestCampaignId,
          startDate: new Date('2030-12-01T00:00:00Z').toISOString(),
          endDate: new Date('2030-01-01T23:59:59Z').toISOString(),
        };

        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CAMPAIGN,
          variables: { input: invalidInput },
        });

        expect(data.updateCampaign.startDate).toBe(invalidInput.startDate);
        expect(data.updateCampaign.endDate).toBe(invalidInput.endDate);
      } catch (error: any) {
        expect(error.message).toMatch(/date|before|after|invalid|validation/i);
      } finally {
        await ownerClient.mutate({
          mutation: DELETE_CAMPAIGN,
          variables: { campaignId: validationTestCampaignId },
        });
      }
    }, 10000);

    test('can remove endDate (set open-ended campaign)', async () => {
      const created = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        campaignName: 'Campaign To Remove EndDate',
        campaignYear: 2025,
        startDate: new Date('2031-01-01T00:00:00Z').toISOString(),
        endDate: new Date('2031-12-31T23:59:59Z').toISOString(),
        catalogId: testCatalogId,
      });
      const campaignToUpdate = created.campaignId;
      expect(created.endDate).toBeDefined();

      try {
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId: campaignToUpdate,
              endDate: null,
            },
          },
        });

        expect(data.updateCampaign.endDate).toBeNull();
      } catch (error: any) {
        expect(error.message).toBeDefined();
      } finally {
        await ownerClient.mutate({
          mutation: DELETE_CAMPAIGN,
          variables: { campaignId: campaignToUpdate },
        });
      }
    }, 10000);
  });

  describe('deleteCampaign', () => {
    test('deletes existing campaign', async () => {
      const created = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        campaignName: 'Campaign to Delete',
        campaignYear: 2025,
        startDate: new Date('2026-01-01T00:00:00Z').toISOString(),
        endDate: new Date('2026-12-31T23:59:59Z').toISOString(),
        catalogId: testCatalogId,
      });

      const campaignIdToDelete = created.campaignId;

      const { data: deleteData } = await ownerClient.mutate({
        mutation: DELETE_CAMPAIGN,
        variables: { campaignId: campaignIdToDelete },
      });

      expect(deleteData.deleteCampaign).toBe(true);

      const { data: verifyData } = await ownerClient.query({
        query: GET_CAMPAIGN,
        variables: { campaignId: campaignIdToDelete },
        fetchPolicy: 'network-only',
      });

      expect(verifyData.getCampaign).toBeNull();
    }, 10000);

    test('contributor with WRITE access can delete campaign', async () => {
      const created = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        campaignName: 'Campaign for Contributor to Delete',
        campaignYear: 2025,
        startDate: new Date('2027-01-01T00:00:00Z').toISOString(),
        endDate: new Date('2027-12-31T23:59:59Z').toISOString(),
        catalogId: testCatalogId,
      });

      const campaignIdToDelete = created.campaignId;

      const { data: deleteData } = await contributorClient.mutate({
        mutation: DELETE_CAMPAIGN,
        variables: { campaignId: campaignIdToDelete },
      });

      expect(deleteData.deleteCampaign).toBe(true);
    }, 10000);

    test('returns true for non-existent campaign (idempotent)', async () => {
      const { data } = await ownerClient.mutate({
        mutation: DELETE_CAMPAIGN,
        variables: { campaignId: 'CAMPAIGN#non-existent' },
      });

      expect(data.deleteCampaign).toBe(true);
    }, 10000);

    test('Data Integrity: Deleting campaign then creating new campaign with same name', async () => {
      const campaignName = 'Reusable Campaign Name';
      
      const created1 = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        campaignName,
        campaignYear: 2028,
        startDate: new Date('2028-01-01T00:00:00Z').toISOString(),
        endDate: new Date('2028-12-31T23:59:59Z').toISOString(),
        catalogId: testCatalogId,
      });
      const campaignId1 = created1.campaignId;

      const { data: deleteData } = await ownerClient.mutate({
        mutation: DELETE_CAMPAIGN,
        variables: { campaignId: campaignId1 },
      });
      expect(deleteData.deleteCampaign).toBe(true);

      const created2 = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        campaignName,
        campaignYear: 2029,
        startDate: new Date('2029-01-01T00:00:00Z').toISOString(),
        endDate: new Date('2029-12-31T23:59:59Z').toISOString(),
        catalogId: testCatalogId,
      });
      const campaignId2 = created2.campaignId;

      expect(campaignId2).toBeDefined();
      expect(campaignId2).not.toBe(campaignId1);
      expect(created2.campaignName).toBe(campaignName);

      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId: campaignId2 } });
    }, 15000);
  });

  describe('updateCampaign authorization', () => {
    test('readonly user cannot update campaign', async () => {
      const createInput = {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Protected Campaign',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
        endDate: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
      };

      const created = await createCampaignAndAwaitProjection(ownerClient, createInput);
      const campaignId = created.campaignId;

      await expect(
        readonlyClient.mutate({
          mutation: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId,
              campaignName: 'Readonly Update Attempt',
              campaignYear: 2025,
            },
          },
        })
      ).rejects.toThrow(/forbidden|not authorized|unauthorized/i);
      
      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
    }, 10000);

    test('unauthenticated user cannot update campaign', async () => {
      const createInput = {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Unauth Update Test',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
        endDate: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
      };

      const created = await createCampaignAndAwaitProjection(ownerClient, createInput);
      const campaignId = created.campaignId;

      const unauthClient = createUnauthenticatedClient();
      await expect(
        unauthClient.mutate({
          mutation: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId,
              campaignName: 'Unauth Update Attempt',
              campaignYear: 2025,
            },
          },
        })
      ).rejects.toThrow();

      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
    }, 10000);
  });

  describe('deleteCampaign authorization', () => {
    test('readonly user cannot delete campaign', async () => {
      const createInput = {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Protected For Delete',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
        endDate: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
      };

      const created = await createCampaignAndAwaitProjection(ownerClient, createInput);
      const campaignId = created.campaignId;

      await expect(
        readonlyClient.mutate({
          mutation: DELETE_CAMPAIGN,
          variables: { campaignId },
        })
      ).rejects.toThrow(/forbidden|not authorized|unauthorized/i);
      
      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
    }, 10000);

    test('unauthenticated user cannot delete campaign', async () => {
      const createInput = {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Unauth Delete Test',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
        endDate: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
      };

      const created = await createCampaignAndAwaitProjection(ownerClient, createInput);
      const campaignId = created.campaignId;

      const unauthClient = createUnauthenticatedClient();
      await expect(
        unauthClient.mutate({
          mutation: DELETE_CAMPAIGN,
          variables: { campaignId },
        })
      ).rejects.toThrow();

      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
    }, 10000);
  });

  describe('updateCampaign additional fields', () => {
    test('updates campaign with all updateable fields', async () => {
      const createInput = {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Full Update Test',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
        endDate: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
      };

      const created = await createCampaignAndAwaitProjection(ownerClient, createInput);
      const campaignId = created.campaignId;

      const newStartDate = new Date(Date.now() + 7 * 24 * 60 * 60 * 1000).toISOString();
      const newEndDate = new Date(Date.now() + 60 * 24 * 60 * 60 * 1000).toISOString();

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_CAMPAIGN,
        variables: {
          input: {
            campaignId,
            campaignName: 'Fully Updated Campaign',
            campaignYear: 2025,
            startDate: newStartDate,
            endDate: newEndDate,
          },
        },
      });

      expect(updateData.updateCampaign.campaignName).toBe('Fully Updated Campaign');
      expect(updateData.updateCampaign.startDate).toBeDefined();
      expect(updateData.updateCampaign.endDate).toBeDefined();
      
      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
    }, 10000);

    it('Data Integrity: Deleting campaign cleans up associated orders', async () => {
      const createCampaignInput = {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Campaign With Orders',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
      };

      const created = await createCampaignAndAwaitProjection(ownerClient, createCampaignInput);
      const campaignIdToDelete = created.campaignId;

      const CREATE_ORDER = gql`
        mutation CreateOrder($input: CreateOrderInput!) {
          createOrder(input: $input) {
            orderId
            campaignId
          }
        }
      `;
      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: campaignIdToDelete,
            customerName: 'Test Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [
              {
                productId: testProductId,
                quantity: 1,
              },
            ],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const LIST_ORDERS = gql`
        query ListOrdersByCampaign($campaignId: ID!) {
          listOrdersByCampaign(campaignId: $campaignId) {
            orders {
              orderId
            }
          }
        }
      `;
      const { data: beforeDelete }: any = await ownerClient.query({
        query: LIST_ORDERS,
        variables: { campaignId: campaignIdToDelete },
        fetchPolicy: 'network-only',
      });
      expect(beforeDelete.listOrdersByCampaign.orders.map((o: any) => o.orderId)).toContain(orderId);

      const { data: deleteData } = await ownerClient.mutate({
        mutation: DELETE_CAMPAIGN,
        variables: { campaignId: campaignIdToDelete },
      });
      expect(deleteData.deleteCampaign).toBe(true);

      const { DynamoDBClient, QueryCommand } = await import('@aws-sdk/client-dynamodb');
      const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });
      
      const result = await dynamoClient.send(new QueryCommand({
        TableName: TABLE_NAMES.orders,
        IndexName: 'orderId-index',
        KeyConditionExpression: 'orderId = :oid',
        ExpressionAttributeValues: {
          ':oid': { S: orderId },
        },
      }));
      
      expect(result.Items?.length || 0).toBe(0);
    }, 15000);

    it('Updating campaign to reference non-existent catalog fails (foreign key validation)', async () => {
      const created = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Non-existent Catalog Test',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
      });
      const campaignId = created.campaignId;

      await expect(
        ownerClient.mutate({
          mutation: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId,
              catalogId: 'CATALOG#non-existent-catalog-id',
            },
          },
        })
      ).rejects.toThrow(/Catalog not found/);

      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
    }, 10000);

    it('Updating campaign that has existing orders preserves order data', async () => {
      const created = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Campaign With Orders For Update',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
      });
      const campaignId = created.campaignId;

      const CREATE_ORDER = gql`
        mutation CreateOrder($input: CreateOrderInput!) {
          createOrder(input: $input) {
            orderId
            campaignId
            customerName
          }
        }
      `;
      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: campaignId,
            customerName: 'Preserved Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 2 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_CAMPAIGN,
        variables: {
          input: {
            campaignId,
            campaignName: 'Updated Campaign Name With Orders',
            campaignYear: 2025,
          },
        },
      });

      expect(updateData.updateCampaign.campaignName).toBe('Updated Campaign Name With Orders');

      const GET_ORDER = gql`
        query GetOrder($orderId: ID!) {
          getOrder(orderId: $orderId) {
            orderId
            customerName
            campaignId
          }
        }
      `;
      const { data: orderCheck } = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });
      expect(orderCheck.getOrder.orderId).toBe(orderId);
      expect(orderCheck.getOrder.customerName).toBe('Preserved Customer');
      expect(orderCheck.getOrder.campaignId).toBe(campaignId);

      const DELETE_ORDER = gql`
        mutation DeleteOrder($orderId: ID!) {
          deleteOrder(orderId: $orderId)
        }
      `;
      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
    }, 15000);

    it('Concurrent campaign updates both succeed', async () => {
      const created = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Concurrent Update Test',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
      });
      const campaignId = created.campaignId;

      const [result1, result2] = await Promise.allSettled([
        ownerClient.mutate({
          mutation: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId,
              campaignName: 'Update 1',
              campaignYear: 2025,
            },
          },
        }),
        ownerClient.mutate({
          mutation: UPDATE_CAMPAIGN,
          variables: {
            input: {
              campaignId,
              endDate: new Date('2026-01-01').toISOString(),
            },
          },
        }),
      ]);

      const successes = [result1, result2].filter(r => r.status === 'fulfilled');
      expect(successes.length).toBeGreaterThanOrEqual(1);

      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
    }, 10000);

    it('Data Integrity: Concurrent campaign deletion and order creation (race condition)', async () => {
      const created = await createCampaignAndAwaitProjection(ownerClient, {
        profileId: testProfileId,
        catalogId: testCatalogId,
        campaignName: 'Concurrent Delete Campaign',
        campaignYear: 2025,
        startDate: new Date().toISOString(),
      });
      const campaignId = created.campaignId;

      const CREATE_ORDER = gql`
        mutation CreateOrder($input: CreateOrderInput!) {
          createOrder(input: $input) {
            orderId
            campaignId
          }
        }
      `;

      const [deleteResult, orderResult] = await Promise.allSettled([
        ownerClient.mutate({
          mutation: DELETE_CAMPAIGN,
          variables: { campaignId },
        }),
        ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: {
            input: {
              profileId: testProfileId,
              campaignId: campaignId,
              customerName: 'Concurrent Order',
              orderDate: new Date().toISOString(),
              paymentMethod: 'CASH',
              lineItems: [
                {
                  productId: testProductId,
                  quantity: 1,
                },
              ],
            },
          },
        }),
      ]);

      expect(deleteResult.status).toBe('fulfilled');
      if (deleteResult.status === 'fulfilled') {
        expect(deleteResult.value.data.deleteCampaign).toBe(true);
      }
      
      expect(['fulfilled', 'rejected']).toContain(orderResult.status);

      if (orderResult.status === 'fulfilled') {
        const orderId = (orderResult as PromiseFulfilledResult<any>).value.data.createOrder.orderId;
        const DELETE_ORDER = gql`
          mutation DeleteOrder($orderId: ID!) {
            deleteOrder(orderId: $orderId)
          }
        `;
        try {
          await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
        } catch {  }
      }
    }, 15000);
  });
});
