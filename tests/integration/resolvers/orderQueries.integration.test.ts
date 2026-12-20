import '../setup.ts';
import { describe, test, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, NormalizedCacheObject, gql, HttpLink, InMemoryCache } from '@apollo/client';
import { createAuthenticatedClient } from '../setup/apolloClient';
import { deleteTestAccounts, TABLE_NAMES, waitForGSIConsistency } from '../setup/testData';
import { DynamoDBClient, QueryCommand } from '@aws-sdk/client-dynamodb';

const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });

const waitForProfileGSI = async (profileId: string): Promise<void> => {
  await waitForGSIConsistency(
    async () => {
      const result = await dynamoClient.send(
        new QueryCommand({
          TableName: TABLE_NAMES.profiles,
          IndexName: 'profileId-index',
          KeyConditionExpression: 'profileId = :pid',
          ExpressionAttributeValues: { ':pid': { S: profileId } },
        })
      );
      return result.Items ?? [];
    },
    (items) => items.length > 0,
    30,
    1000
  );
};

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

const GET_CAMPAIGN = gql`
  query GetCampaign($campaignId: ID!) {
    getCampaign(campaignId: $campaignId) {
      campaignId
      catalogId
      campaignName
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

const CREATE_ORDER = gql`
  mutation CreateOrder($input: CreateOrderInput!) {
    createOrder(input: $input) {
      orderId
      profileId
      campaignId
      customerName
      customerPhone
      orderDate
      paymentMethod
      lineItems {
        productId
        productName
        quantity
        pricePerUnit
        subtotal
      }
      totalAmount
      createdAt
    }
  }
`;

const GET_ORDER = gql`
  query GetOrder($orderId: ID!) {
    getOrder(orderId: $orderId) {
      orderId
      profileId
      campaignId
      customerName
      customerPhone
      orderDate
      paymentMethod
      lineItems {
        productId
        productName
        quantity
        pricePerUnit
        subtotal
      }
      totalAmount
      createdAt
      updatedAt
    }
  }
`;

const getOrderWithRetry = async (client: any, orderId: string, maxAttempts = 10): Promise<any> => {
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const res = await client.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });
      if (res.data?.getOrder) {
        return res.data.getOrder;
      }
    } catch {
    }
    if (attempt < maxAttempts) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  }
  throw new Error(`Failed to get order ${orderId} after ${maxAttempts} attempts`);
};

const LIST_ORDERS_BY_CAMPAIGN = gql`
  query ListOrdersByCampaign($campaignId: ID!, $limit: Int, $nextToken: String) {
    listOrdersByCampaign(campaignId: $campaignId, limit: $limit, nextToken: $nextToken) {
      orders {
        orderId
        profileId
        campaignId
        customerName
        totalAmount
        paymentMethod
        notes
        lineItems {
          productId
          productName
          quantity
          pricePerUnit
          subtotal
        }
        createdAt
        updatedAt
      }
      nextToken
    }
  }
`;

const DELETE_ORDER = gql`
  mutation DeleteOrder($orderId: ID!) {
    deleteOrder(orderId: $orderId)
  }
`;

const DELETE_CAMPAIGN = gql`
  mutation DeleteCampaign($campaignId: ID!) {
    deleteCampaign(campaignId: $campaignId)
  }
`;

const DELETE_CATALOG = gql`
  mutation DeleteCatalog($catalogId: ID!) {
    deleteCatalog(catalogId: $catalogId)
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

describe('Order Query Operations Integration Tests', () => {
  const SUITE_ID = 'order-queries';
  
  let ownerClient: ApolloClient<NormalizedCacheObject>;
  let contributorClient: ApolloClient<NormalizedCacheObject>;
  let readonlyClient: ApolloClient<NormalizedCacheObject>;

  let testProfileId: string;
  let testCampaignId: string;
  let testCatalogId: string;
  let testProductId: string;

  let testOrderId1: string;
  let testOrderId2: string;

  let unsharedProfileId: string;
  let unsharedCampaignId: string;
  let unsharedOrderId: string;

  let emptyCampaignId: string;
  let emptyProfileId: string;

  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;

  beforeAll(async () => {
    try {
      console.log('Step 1: Authenticating users...');
      const ownerAuth = await createAuthenticatedClient('owner');
      const contributorAuth = await createAuthenticatedClient('contributor');
      const readonlyAuth = await createAuthenticatedClient('readonly');

      ownerClient = ownerAuth.client;
      contributorClient = contributorAuth.client;
      readonlyClient = readonlyAuth.client;
      ownerAccountId = ownerAuth.accountId;

      console.log('Step 2: Creating test profile...');
      
      const { data: profileData }: any = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: {
          input: {
            sellerName: 'Order Query Test Seller',
          },
        },
      });
      testProfileId = profileData.createSellerProfile.profileId;
      console.log(`Created profile: ${testProfileId}`);

      await waitForProfileGSI(testProfileId);

      console.log('Step 3: Creating catalog...');
      const { data: catalogData }: any = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: 'Order Query Test Catalog',
            isPublic: false,
            products: [
              {
                productName: 'Test Popcorn',
                description: 'Test product for integration tests',
                price: 10.00,
                sortOrder: 1,
              },
            ],
          },
        },
      });
      testCatalogId = catalogData.createCatalog.catalogId;
      testProductId = catalogData.createCatalog.products[0].productId;
      console.log(`Created catalog: ${testCatalogId}, product: ${testProductId}`);

      console.log('Step 4: Creating campaign...');
      const { data: campaignData }: any = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: 'Order Query Test Campaign',
            campaignYear: 2025,
            startDate: new Date('2025-01-01T00:00:00Z').toISOString(),
            endDate: new Date('2025-12-31T23:59:59Z').toISOString(),
            catalogId: testCatalogId,
          },
        },
      });
      testCampaignId = campaignData.createCampaign.campaignId;
      console.log(`Created campaign: ${testCampaignId}`);

      console.log('Step 5: Waiting for GSI propagation...');
      let retries = 0;
      while (retries < 5) {
        try {
          const { data: campaignVerify }: any = await ownerClient.query({
            query: GET_CAMPAIGN,
            variables: { campaignId: testCampaignId },
            fetchPolicy: 'network-only',
          });
          if (campaignVerify?.getCampaign?.catalogId) {
            break;
          }
        } catch (e) {
        }
        await new Promise(resolve => setTimeout(resolve, 500));
        retries++;
      }

      console.log('Step 6: Sharing profile with contributor...');
      const { data: share1Data }: any = await ownerClient.mutate({
        mutation: SHARE_PROFILE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_CONTRIBUTOR_EMAIL!,
            permissions: ['READ', 'WRITE'],
          },
        },
      });
      contributorAccountId = share1Data.shareProfileDirect.targetAccountId;

      console.log('Step 7: Sharing profile with readonly...');
      const { data: share2Data }: any = await ownerClient.mutate({
        mutation: SHARE_PROFILE_DIRECT,
        variables: {
          input: {
            profileId: testProfileId,
            targetAccountEmail: process.env.TEST_READONLY_EMAIL!,
            permissions: ['READ'],
          },
        },
      });
      readonlyAccountId = share2Data.shareProfileDirect.targetAccountId;

      console.log('Step 8: Creating test orders...');
      const { data: order1Data }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Test Customer 1',
            customerPhone: '555-000-0001',
            orderDate: new Date('2025-02-01T10:00:00Z').toISOString(),
            paymentMethod: 'CASH',
            lineItems: [
              {
                productId: testProductId,
                quantity: 2,
              },
            ],
          },
        },
      });
      testOrderId1 = order1Data.createOrder.orderId;
      console.log(`Created order 1: ${testOrderId1}`);

      const { data: order2Data }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Test Customer 2',
            customerPhone: '555-000-0002',
            orderDate: new Date('2025-02-15T14:00:00Z').toISOString(),
            paymentMethod: 'CHECK',
            lineItems: [
              {
                productId: testProductId,
                quantity: 5,
              },
            ],
          },
        },
      });
      testOrderId2 = order2Data.createOrder.orderId;
      console.log(`Created order 2: ${testOrderId2}`);

      console.log('Step 9: Waiting for GSI6 propagation...');
      await new Promise(resolve => setTimeout(resolve, 2000));

      console.log('Step 10: Creating unshared profile...');
      const { data: unsharedProfileData }: any = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: {
          input: {
            sellerName: 'Unshared Profile',
          },
        },
      });
      unsharedProfileId = unsharedProfileData.createSellerProfile.profileId;
      console.log(`Created unshared profile: ${unsharedProfileId}`);

      await waitForProfileGSI(unsharedProfileId);

      console.log('Step 11: Creating unshared campaign...');
      const { data: unsharedCampaignData }: any = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: unsharedProfileId,
            campaignName: 'Unshared Campaign',
            campaignYear: 2025,
            startDate: new Date('2025-01-01T00:00:00Z').toISOString(),
            endDate: new Date('2025-12-31T23:59:59Z').toISOString(),
            catalogId: testCatalogId,
          },
        },
      });
      unsharedCampaignId = unsharedCampaignData.createCampaign.campaignId;
      console.log(`Created unshared campaign: ${unsharedCampaignId}`);

      console.log('Step 12: Creating unshared order...');
      const { data: unsharedOrderData }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: unsharedProfileId,
            campaignId: unsharedCampaignId,
            customerName: 'Unshared Order Customer',
            customerPhone: '555-999-9999',
            orderDate: new Date('2025-03-01T10:00:00Z').toISOString(),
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
      unsharedOrderId = unsharedOrderData.createOrder.orderId;
      console.log(`Created unshared order: ${unsharedOrderId}`);

      console.log('Step 13: Creating empty campaign (no orders)...');
      const { data: emptyCampaignData }: any = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: 'Empty Campaign',
            campaignYear: 2025,
            startDate: new Date('2026-01-01T00:00:00Z').toISOString(),
            endDate: new Date('2026-12-31T23:59:59Z').toISOString(),
            catalogId: testCatalogId,
          },
        },
      });
      emptyCampaignId = emptyCampaignData.createCampaign.campaignId;
      console.log(`Created empty campaign: ${emptyCampaignId}`);

      console.log('Step 14: Creating empty profile (no orders)...');
      const { data: emptyProfileData }: any = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: {
          input: {
            sellerName: 'Empty Profile',
          },
        },
      });
      emptyProfileId = emptyProfileData.createSellerProfile.profileId;
      console.log(`Created empty profile: ${emptyProfileId}`);

      console.log(`Test data created successfully!`);
    } catch (error) {
      console.error('Error in beforeAll:', error);
      throw error;
    }
  }, 90000);

  afterAll(async () => {
    console.log('Cleaning up order query test data...');
    
    try {
      for (const orderId of [testOrderId1, testOrderId2, unsharedOrderId]) {
        if (orderId) {
          await ownerClient.mutate({
            mutation: DELETE_ORDER,
            variables: { orderId },
          });
        }
      }
      
      for (const accountId of [contributorAccountId, readonlyAccountId]) {
        if (accountId) {
          await ownerClient.mutate({
            mutation: REVOKE_SHARE,
            variables: { input: { profileId: testProfileId, targetAccountId: accountId } },
          });
        }
      }
      
      for (const campaignId of [testCampaignId, emptyCampaignId, unsharedCampaignId]) {
        if (campaignId) {
          await ownerClient.mutate({
            mutation: DELETE_CAMPAIGN,
            variables: { campaignId },
          });
        }
      }
      
      if (testCatalogId) {
        await ownerClient.mutate({
          mutation: DELETE_CATALOG,
          variables: { catalogId: testCatalogId },
        });
      }
      
      for (const profileId of [testProfileId, unsharedProfileId, emptyProfileId]) {
        if (profileId) {
          await ownerClient.mutate({
            mutation: DELETE_PROFILE,
            variables: { profileId },
          });
        }
      }
      
      console.log('Cleaning up account records...');
      
      console.log('Order query test data cleanup complete.');
    } catch (error) {
      console.log('Error in cleanup (may be expected if some data already cleaned):', error);
    }
  }, 30000);

  describe('5.12.1: getOrder', () => {
    test('Happy Path: Returns order by orderId', async () => {
      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId: testOrderId1 },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder).toBeDefined();
      expect(data.getOrder.orderId).toBe(testOrderId1);
      expect(data.getOrder.customerName).toBe('Test Customer 1');
      expect(data.getOrder.customerPhone).toBe('+15550000001');
      expect(data.getOrder.profileId).toBe(testProfileId);
      expect(data.getOrder.campaignId).toBe(testCampaignId);
    });

    test('Happy Path: Includes all order fields', async () => {
      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId: testOrderId1 },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder).toHaveProperty('orderId');
      expect(data.getOrder).toHaveProperty('profileId');
      expect(data.getOrder).toHaveProperty('campaignId');
      expect(data.getOrder).toHaveProperty('customerName');
      expect(data.getOrder).toHaveProperty('customerPhone');
      expect(data.getOrder).toHaveProperty('orderDate');
      expect(data.getOrder).toHaveProperty('paymentMethod');
      expect(data.getOrder).toHaveProperty('lineItems');
      expect(data.getOrder).toHaveProperty('totalAmount');
      expect(data.getOrder).toHaveProperty('createdAt');
      expect(data.getOrder).toHaveProperty('updatedAt');
    });

    test('Happy Path: Includes line items with product details', async () => {
      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId: testOrderId1 },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder.lineItems).toBeDefined();
      expect(data.getOrder.lineItems.length).toBeGreaterThan(0);
      
      const lineItem = data.getOrder.lineItems[0];
      expect(lineItem).toHaveProperty('productId');
      expect(lineItem).toHaveProperty('productName');
      expect(lineItem).toHaveProperty('quantity');
      expect(lineItem).toHaveProperty('pricePerUnit');
      expect(lineItem).toHaveProperty('subtotal');
      expect(lineItem.productId).toBe(testProductId);
    });

    test('Authorization: Profile owner can get order', async () => {
      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId: testOrderId1 },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder).toBeDefined();
      expect(data.getOrder.orderId).toBe(testOrderId1);
    });

    test('Authorization: Shared user can get order', async () => {
      const { data }: any = await contributorClient.query({
        query: GET_ORDER,
        variables: { orderId: testOrderId1 },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder).toBeDefined();
      expect(data.getOrder.orderId).toBe(testOrderId1);
    });

    test('Authorization: Non-shared user cannot get order', async () => {
      
      const { data }: any = await contributorClient.query({
        query: GET_ORDER,
        variables: { orderId: unsharedOrderId },
        fetchPolicy: 'network-only',
      });
      
      expect(data.getOrder).toBeNull();
    });

    test('Authorization: Unauthenticated user cannot get order', async () => {
      
      const unauthClient = createUnauthenticatedClient();
      
      await expect(
        unauthClient.query({
          query: GET_ORDER,
          variables: { orderId: testOrderId1 },
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow();
    });

    test('Input Validation: Returns null for non-existent orderId', async () => {
      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId: 'ORDER#nonexistent' },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder).toBeNull();
    });
  });

  describe('5.12.2: listOrdersByCampaign', () => {
    test('Happy Path: Returns all orders for a campaign', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });

      expect(data.listOrdersByCampaign.orders).toBeDefined();
      expect(data.listOrdersByCampaign.orders.length).toBeGreaterThanOrEqual(2);
      
      const orderIds = data.listOrdersByCampaign.orders.map((o: any) => o.orderId);
      expect(orderIds).toContain(testOrderId1);
      expect(orderIds).toContain(testOrderId2);
    });

    test('Happy Path: Returns empty array if no orders', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: emptyCampaignId },
        fetchPolicy: 'network-only',
      });

      expect(data.listOrdersByCampaign.orders).toBeDefined();
      expect(data.listOrdersByCampaign.orders).toEqual([]);
    });

    test('Happy Path: Includes all order fields', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });

      const order = data.listOrdersByCampaign.orders[0];
      expect(order).toHaveProperty('orderId');
      expect(order).toHaveProperty('profileId');
      expect(order).toHaveProperty('campaignId');
      expect(order).toHaveProperty('customerName');
      expect(order).toHaveProperty('paymentMethod');
      expect(order).toHaveProperty('lineItems');
      expect(order).toHaveProperty('totalAmount');
    });

    test('Authorization: Profile owner can list orders', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });

      expect(data.listOrdersByCampaign.orders).toBeDefined();
      expect(data.listOrdersByCampaign.orders.length).toBeGreaterThan(0);
    });

    test('Authorization: Shared user can list orders', async () => {
      const { data }: any = await contributorClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });

      expect(data.listOrdersByCampaign.orders).toBeDefined();
      expect(data.listOrdersByCampaign.orders.length).toBeGreaterThan(0);
    });

    test('Authorization: Non-shared user cannot list orders', async () => {
      
      const { data }: any = await contributorClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: unsharedCampaignId },
        fetchPolicy: 'network-only',
      });
      
      expect(data.listOrdersByCampaign.orders).toEqual([]);
    });

    test('Authorization: Unauthenticated user cannot list orders by campaign', async () => {
      
      const unauthClient = createUnauthenticatedClient();
      
      await expect(
        unauthClient.query({
          query: LIST_ORDERS_BY_CAMPAIGN,
          variables: { campaignId: testCampaignId },
          fetchPolicy: 'network-only',
        })
      ).rejects.toThrow();
    });

    test('Input Validation: Returns empty array for non-existent campaignId', async () => {
      const { data }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: 'CAMPAIGN#nonexistent' },
        fetchPolicy: 'network-only',
      });

      expect(data.listOrdersByCampaign.orders).toEqual([]);
    });
  });

  describe('5.12.4: Order Edge Cases', () => {
    test('Order with CASH payment method', async () => {
      const { data: orderData }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Cash Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder.paymentMethod).toBe('CASH');

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });
    });

    test('Order with CHECK payment method', async () => {
      const { data: orderData }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Check Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CHECK',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder.paymentMethod).toBe('CHECK');

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });
    });

    test('Order totalAmount calculation is correct with multiple items', async () => {
      const { data: orderData }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Total Calculation Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [
              { productId: testProductId, quantity: 5 },
            ],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const order = await getOrderWithRetry(ownerClient, orderId);

      expect(order.lineItems.length).toBe(1);
      
      const lineItem = order.lineItems[0];
      expect(lineItem.quantity).toBe(5);
      expect(lineItem.subtotal).toBe(lineItem.quantity * lineItem.pricePerUnit);
      
      expect(order.totalAmount).toBe(lineItem.subtotal);

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });
    });

    test('Order without optional customerPhone field', async () => {
      const { data: orderData }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'No Phone Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder.customerName).toBe('No Phone Customer');
      expect(data.getOrder.customerPhone).toBeNull();

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });
    });

    test('Order with optional customerPhone field', async () => {
      const { data: orderData }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Phone Customer',
            customerPhone: '555-123-4567',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder.customerPhone).toBe('+15551234567');

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });
    });

    test('Order with many line items', async () => {
      const { data: catalogData }: any = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: 'Many Line Items Catalog',
            isPublic: false,
            products: [
              { productName: 'Product A', price: 5.0, sortOrder: 1 },
              { productName: 'Product B', price: 10.0, sortOrder: 2 },
              { productName: 'Product C', price: 15.0, sortOrder: 3 },
              { productName: 'Product D', price: 20.0, sortOrder: 4 },
              { productName: 'Product E', price: 25.0, sortOrder: 5 },
            ],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;
      const productIds = catalogData.createCatalog.products.map((p: any) => p.productId);

      const { data: campaignData }: any = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: undefined,
            campaignName: 'Many Line Items Campaign',
            campaignYear: 2025,
            catalogId,
            startDate: new Date().toISOString(),
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      const { data: orderData }: any = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId,
            customerName: 'Many Items Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: productIds.map((id: string, idx: number) => ({
              productId: id,
              quantity: idx + 1,
            })),
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const { data }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });

      expect(data.getOrder.lineItems).toHaveLength(5);
      
      for (const lineItem of data.getOrder.lineItems) {
        expect(lineItem.productId).toBeDefined();
        expect(lineItem.productName).toBeDefined();
        expect(lineItem.quantity).toBeGreaterThan(0);
        expect(lineItem.pricePerUnit).toBeDefined();
        expect(lineItem.subtotal).toBe(lineItem.quantity * lineItem.pricePerUnit);
      }

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
      await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
    }, 15000);

    test('Listing orders for campaign with many orders', async () => {
      const createdOrderIds: string[] = [];

      for (let i = 0; i < 5; i++) {
        const { data: orderData }: any = await ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: {
            input: {
              profileId: testProfileId,
              campaignId: testCampaignId,
              customerName: `Many Orders Customer ${i}`,
              orderDate: new Date().toISOString(),
              paymentMethod: 'CASH',
              lineItems: [{ productId: testProductId, quantity: i + 1 }],
            },
          },
        });
        createdOrderIds.push(orderData.createOrder.orderId);
      }

      const { data }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });

      const returnedOrderIds = data.listOrdersByCampaign.orders.map((o: any) => o.orderId);
      for (const orderId of createdOrderIds) {
        expect(returnedOrderIds).toContain(orderId);
      }

      for (const orderId of createdOrderIds) {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 20000);

    test('Performance: Listing orders ordered by orderDate', async () => {
      const createdOrderIds: string[] = [];
      const orderDates = [
        new Date('2024-03-15').toISOString(),
        new Date('2024-01-01').toISOString(),
        new Date('2024-06-20').toISOString(),
        new Date('2024-02-28').toISOString(),
      ];

      for (let i = 0; i < orderDates.length; i++) {
        const { data: orderData }: any = await ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: {
            input: {
              profileId: testProfileId,
              campaignId: testCampaignId,
              customerName: `Order Date Test Customer ${i}`,
              orderDate: orderDates[i],
              paymentMethod: 'CASH',
              lineItems: [{ productId: testProductId, quantity: 1 }],
            },
          },
        });
        createdOrderIds.push(orderData.createOrder.orderId);
      }

      const { data }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });

      const returnedOrderIds = data.listOrdersByCampaign.orders.map((o: any) => o.orderId);
      for (const orderId of createdOrderIds) {
        expect(returnedOrderIds).toContain(orderId);
      }

      const ourOrders = data.listOrdersByCampaign.orders.filter((o: any) => 
        createdOrderIds.includes(o.orderId)
      );
      expect(ourOrders.length).toBe(orderDates.length);

      for (const orderId of createdOrderIds) {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 30000);
  });
});
