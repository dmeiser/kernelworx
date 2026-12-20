import '../setup.ts';
import { describe, test, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, NormalizedCacheObject, gql } from '@apollo/client';
import { createAuthenticatedClient } from '../setup/apolloClient';
import { deleteCatalogWithRetry, deleteTestAccounts } from '../setup/testData';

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

const UPDATE_ORDER = gql`
  mutation UpdateOrder($input: UpdateOrderInput!) {
    updateOrder(input: $input) {
      orderId
      customerName
      customerPhone
      paymentMethod
      lineItems {
        productId
        productName
        quantity
        pricePerUnit
        subtotal
      }
      totalAmount
      updatedAt
      status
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

const LIST_ORDERS_BY_CAMPAIGN = gql`
  query ListOrdersByCampaign($campaignId: ID!) {
    listOrdersByCampaign(campaignId: $campaignId) {
      orders {
        orderId
      }
    }
  }
`;

const GET_ORDER = gql`
  query GetOrder($orderId: ID!) {
    getOrder(orderId: $orderId) {
      orderId
      customerName
      orderDate
      paymentMethod
      status
    }
  }
`;

const CREATE_PAYMENT_METHOD = gql`
  mutation CreatePaymentMethod($name: String!) {
    createPaymentMethod(name: $name) {
      name
      qrCodeUrl
    }
  }
`;

const DELETE_PAYMENT_METHOD = gql`
  mutation DeletePaymentMethod($name: String!) {
    deletePaymentMethod(name: $name)
  }
`;

describe('Order Operations Integration Tests', () => {
  const SUITE_ID = 'order-operations';
  
  let ownerClient: ApolloClient<NormalizedCacheObject>;
  let contributorClient: ApolloClient<NormalizedCacheObject>;
  let readonlyClient: ApolloClient<NormalizedCacheObject>;

  let testProfileId: string;
  let testCampaignId: string;
  let testCatalogId: string;
  let testProductId: string;
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;

  beforeAll(async () => {
    const ownerAuth = await createAuthenticatedClient('owner');
    const contributorAuth = await createAuthenticatedClient('contributor');
    const readonlyAuth = await createAuthenticatedClient('readonly');

    ownerClient = ownerAuth.client;
    contributorClient = contributorAuth.client;
    readonlyClient = readonlyAuth.client;
    ownerAccountId = ownerAuth.accountId;

    await ownerClient.cache.reset();
    await contributorClient.cache.reset();
    await readonlyClient.cache.reset();

    console.log('Creating test profile, catalog, and campaign...');
    
    const { data: profileData } = await ownerClient.mutate({
      mutation: CREATE_SELLER_PROFILE,
      variables: {
        input: {
          sellerName: 'Order Test Seller',
        },
      },
    });
    testProfileId = profileData.createSellerProfile.profileId;

    const { data: catalogData } = await ownerClient.mutate({
      mutation: CREATE_CATALOG,
      variables: {
        input: {
          catalogName: 'Order Test Catalog',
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

    const { data: campaignData } = await ownerClient.mutate({
      mutation: CREATE_CAMPAIGN,
      variables: {
        input: {
          profileId: testProfileId,
          campaignName: 'Order Test Campaign',
          campaignYear: 2025,
          startDate: new Date('2025-01-01T00:00:00Z').toISOString(),
          endDate: new Date('2025-12-31T23:59:59Z').toISOString(),
          catalogId: testCatalogId,
        },
      },
    });
    testCampaignId = campaignData.createCampaign.campaignId;

    let retries = 0;
    while (retries < 5) {
      try {
        const { data: campaignVerify } = await ownerClient.query({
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

    const { data: share1Data } = await ownerClient.mutate({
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

    const { data: share2Data } = await ownerClient.mutate({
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

    console.log(`Test data created: Profile=${testProfileId}, Campaign=${testCampaignId}, Product=${testProductId}`);
  }, 30000);

  afterAll(async () => {
    console.log('Cleaning up test data...');
    
    try {
      const { data: ordersData } = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });
      for (const order of ordersData.listOrdersByCampaign.orders || []) {
        await ownerClient.mutate({
          mutation: DELETE_ORDER,
          variables: { orderId: order.orderId },
        });
      }
    } catch (e) {
      console.log('Error cleaning up orders:', e);
    }
    
    try {
      await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: { input: { profileId: testProfileId, targetAccountId: contributorAccountId } },
      });
      await ownerClient.mutate({
        mutation: REVOKE_SHARE,
        variables: { input: { profileId: testProfileId, targetAccountId: readonlyAccountId } },
      });
    } catch (e) {
      console.log('Error revoking shares:', e);
    }
    
    try {
      await ownerClient.mutate({
        mutation: DELETE_CAMPAIGN,
        variables: { campaignId: testCampaignId },
      });
    } catch (e) {
      console.log('Error deleting campaign:', e);
    }
    
    try {
      await ownerClient.mutate({
        mutation: DELETE_CATALOG,
        variables: { catalogId: testCatalogId },
      });
    } catch (e) {
      console.log('Error deleting catalog:', e);
    }
    
    try {
      await ownerClient.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId: testProfileId },
      });
    } catch (e) {
      console.log('Error deleting profile:', e);
    }
    
    console.log('Cleaning up account records...');
    
    console.log('Test data cleanup complete.');
  }, 30000);

  describe('createOrder', () => {
    test('creates order with valid line items', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'John Doe',
        customerPhone: '+15551234567',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 2,
          },
        ],
        notes: 'Test order from integration test',
      };

      const { data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input },
      });

      expect(data.createOrder).toBeDefined();
      expect(data.createOrder.orderId).toBeDefined();
      expect(data.createOrder.customerName).toBe('John Doe');
      expect(data.createOrder.paymentMethod).toBe('CASH');
      expect(data.createOrder.lineItems).toHaveLength(1);
      expect(data.createOrder.lineItems[0].quantity).toBe(2);
      expect(data.createOrder.lineItems[0].productName).toBe('Test Popcorn');
      expect(data.createOrder.lineItems[0].pricePerUnit).toBe(10.00);
      expect(data.createOrder.totalAmount).toBe(20.00);

    }, 10000);

    test('contributor with WRITE access can create order', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Jane Smith',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CHECK',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data } = await contributorClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input },
      });

      expect(data.createOrder).toBeDefined();
      expect(data.createOrder.customerName).toBe('Jane Smith');

    }, 10000);

    test('rejects order with non-existent product', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Test Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: 'PRODUCT#non-existent-product',
            quantity: 1,
          },
        ],
      };

      await expect(
        ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: { input },
        })
      ).rejects.toThrow(/not found|does not exist/i);
    }, 10000);

    test('rejects order with invalid campaign', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: 'CAMPAIGN#non-existent-campaign',
        customerName: 'Test Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      await expect(
        ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: { input },
        })
      ).rejects.toThrow(/not found|does not exist|invalid/i);
    }, 10000);
  });

  describe('updateOrder', () => {
    test('updates order customer name', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Original Name',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const updateInput = {
        orderId,
        customerName: 'Updated Name',
      };

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_ORDER,
        variables: { input: updateInput },
      });

      expect(updateData.updateOrder.customerName).toBe('Updated Name');
      expect(updateData.updateOrder.orderId).toBe(orderId);
    }, 10000);

    test('contributor with WRITE access can update order', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Original Name',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const updateInput = {
        orderId,
        customerName: 'Updated by Contributor',
      };

      const { data: updateData } = await contributorClient.mutate({
        mutation: UPDATE_ORDER,
        variables: { input: updateInput },
      });

      expect(updateData.updateOrder.customerName).toBe('Updated by Contributor');
    }, 10000);

    test('rejects update with non-existent orderId', async () => {
      const updateInput = {
        orderId: 'ORDER#non-existent-order',
        customerName: 'Updated Name',
      };

      await expect(
        ownerClient.mutate({
          mutation: UPDATE_ORDER,
          variables: { input: updateInput },
        })
      ).rejects.toThrow(/not found|does not exist/i);
    }, 10000);
  });

  describe('deleteOrder', () => {
    test('deletes existing order', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'To Be Deleted',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const { data: deleteData } = await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });

      expect(deleteData.deleteOrder).toBe(true);
      
    }, 10000);

    test('contributor with WRITE access can delete order', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'To Be Deleted by Contributor',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const { data: deleteData } = await contributorClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });

      expect(deleteData.deleteOrder).toBe(true);
    }, 10000);

    test('returns true for non-existent order (idempotent)', async () => {
      const { data } = await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId: 'ORDER#non-existent-order' },
      });

      expect(data.deleteOrder).toBe(true);
    }, 10000);

    test('Data Integrity: Deleted order cannot be retrieved with getOrder', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Get After Delete Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const { data: getBeforeData }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });
      expect(getBeforeData.getOrder).toBeDefined();
      expect(getBeforeData.getOrder.orderId).toBe(orderId);

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });

      const { data: getAfterData }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });
      expect(getAfterData.getOrder).toBeNull();
    }, 15000);

    test('Data Integrity: Deleted order does not appear in listOrdersByCampaign', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'List After Delete Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CHECK',
        lineItems: [
          {
            productId: testProductId,
            quantity: 2,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const { data: listBeforeData }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });
      const beforeOrderIds = listBeforeData.listOrdersByCampaign.orders.map((o: any) => o.orderId);
      expect(beforeOrderIds).toContain(orderId);

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });

      const { data: listAfterData }: any = await ownerClient.query({
        query: LIST_ORDERS_BY_CAMPAIGN,
        variables: { campaignId: testCampaignId },
        fetchPolicy: 'network-only',
      });
      const afterOrderIds = listAfterData.listOrdersByCampaign.orders.map((o: any) => o.orderId);
      expect(afterOrderIds).not.toContain(orderId);
    }, 15000);

    test('Data Integrity: Concurrent deletion of same order (idempotent)', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Concurrent Delete Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const [result1, result2] = await Promise.all([
        ownerClient.mutate({
          mutation: DELETE_ORDER,
          variables: { orderId },
        }),
        ownerClient.mutate({
          mutation: DELETE_ORDER,
          variables: { orderId },
        }),
      ]);

      expect(result1.data.deleteOrder).toBe(true);
      expect(result2.data.deleteOrder).toBe(true);

      const { data: verifyData }: any = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });
      expect(verifyData.getOrder).toBeNull();
    }, 15000);
  });

  describe('createOrder authorization', () => {
    test('readonly user cannot create order', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Read Only Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      await expect(
        readonlyClient.mutate({
          mutation: CREATE_ORDER,
          variables: { input },
        })
      ).rejects.toThrow(/forbidden|not authorized|unauthorized/i);
    }, 10000);

    test('SECURITY: non-owner without shares cannot create order on others profile', async () => {
      const { data: newProfile } = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: { input: { sellerName: 'No Share Profile' } },
      });
      const noShareProfileId = newProfile.createSellerProfile.profileId;

      const { data: newCampaign } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: noShareProfileId,
            campaignName: 'No Share Campaign',
            campaignYear: 2025,
            startDate: new Date('2025-01-01').toISOString(),
            catalogId: testCatalogId,
          },
        },
      });
      const noShareCampaignId = newCampaign.createCampaign.campaignId;

      await new Promise(resolve => setTimeout(resolve, 500));

      try {
        const input = {
          profileId: noShareProfileId,
          campaignId: noShareCampaignId,
          customerName: 'Unauthorized Order',
          orderDate: new Date().toISOString(),
          paymentMethod: 'CASH',
          lineItems: [{ productId: testProductId, quantity: 1 }],
        };

        await expect(
          contributorClient.mutate({
            mutation: CREATE_ORDER,
            variables: { input },
          })
        ).rejects.toThrow(/forbidden|not authorized|unauthorized/i);
      } finally {
        await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId: noShareCampaignId } });
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: noShareProfileId } });
      }
    }, 20000);
  });

  describe('updateOrder authorization', () => {
    test('readonly user cannot update order', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Original Name',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      await expect(
        readonlyClient.mutate({
          mutation: UPDATE_ORDER,
          variables: {
            input: {
              orderId,
              customerName: 'Readonly Update Attempt',
            },
          },
        })
      ).rejects.toThrow(/forbidden|not authorized|unauthorized/i);
    }, 10000);

    test('SECURITY: non-owner without shares cannot update order on others profile', async () => {
      const { data: newProfile } = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: { input: { sellerName: 'No Share Update Profile' } },
      });
      const noShareProfileId = newProfile.createSellerProfile.profileId;

      const { data: newCampaign } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: noShareProfileId,
            campaignName: 'No Share Update Campaign',
            campaignYear: 2025,
            startDate: new Date('2025-01-01').toISOString(),
            catalogId: testCatalogId,
          },
        },
      });
      const noShareCampaignId = newCampaign.createCampaign.campaignId;

      await new Promise(resolve => setTimeout(resolve, 500));

      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: noShareProfileId,
            campaignId: noShareCampaignId,
            customerName: 'Protected Order',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      try {
        await expect(
          contributorClient.mutate({
            mutation: UPDATE_ORDER,
            variables: {
              input: {
                orderId,
                customerName: 'Unauthorized Update',
              },
            },
          })
        ).rejects.toThrow(/forbidden|not authorized|unauthorized/i);
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
        await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId: noShareCampaignId } });
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: noShareProfileId } });
      }
    }, 25000);
  });

  describe('deleteOrder authorization', () => {
    test('readonly user cannot delete order', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'To Be Protected',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      await expect(
        readonlyClient.mutate({
          mutation: DELETE_ORDER,
          variables: { orderId },
        })
      ).rejects.toThrow(/forbidden|not authorized|unauthorized/i);
    }, 10000);

    test('SECURITY: non-owner without shares cannot delete order on others profile', async () => {
      const { data: newProfile } = await ownerClient.mutate({
        mutation: CREATE_SELLER_PROFILE,
        variables: { input: { sellerName: 'No Share Delete Profile' } },
      });
      const noShareProfileId = newProfile.createSellerProfile.profileId;

      const { data: newCampaign } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: noShareProfileId,
            campaignName: 'No Share Delete Campaign',
            campaignYear: 2025,
            startDate: new Date('2025-01-01').toISOString(),
            catalogId: testCatalogId,
          },
        },
      });
      const noShareCampaignId = newCampaign.createCampaign.campaignId;

      await new Promise(resolve => setTimeout(resolve, 500));

      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: noShareProfileId,
            campaignId: noShareCampaignId,
            customerName: 'Protected Order Delete',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      try {
        await expect(
          contributorClient.mutate({
            mutation: DELETE_ORDER,
            variables: { orderId },
          })
        ).rejects.toThrow(/forbidden|not authorized|unauthorized/i);
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
        await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId: noShareCampaignId } });
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: noShareProfileId } });
      }
    }, 25000);
  });

  describe('createOrder input validation', () => {
    test('rejects order with empty line items', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Test Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [],
      };

      await expect(
        ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: { input },
        })
      ).rejects.toThrow();
    }, 10000);

    test('rejects order with zero quantity', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Test Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 0,
          },
        ],
      };

      await expect(
        ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: { input },
        })
      ).rejects.toThrow();
    }, 10000);

    test('rejects order with negative quantity', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Test Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: -5,
          },
        ],
      };

      await expect(
        ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: { input },
        })
      ).rejects.toThrow();
    }, 10000);
  });

  describe('updateOrder input validation', () => {
    test('updates order with new line items', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Original Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const updateInput = {
        orderId,
        lineItems: [
          {
            productId: testProductId,
            quantity: 5,
          },
        ],
      };

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_ORDER,
        variables: { input: updateInput },
      });

      expect(updateData.updateOrder.lineItems[0].quantity).toBe(5);
      expect(updateData.updateOrder.totalAmount).toBe(50.00);
    }, 10000);

    test('updates order payment method', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Payment Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [
          {
            productId: testProductId,
            quantity: 1,
          },
        ],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const updateInput = {
        orderId,
        paymentMethod: 'CHECK',
      };

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_ORDER,
        variables: { input: updateInput },
      });

      expect(updateData.updateOrder.paymentMethod).toBe('CHECK');
    }, 10000);

    test('omitting paymentMethod keeps the current value (#506)', async () => {
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Omit PaymentMethod Test',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = createData.createOrder.orderId;

      try {
        const { data: updateData } = await ownerClient.mutate({
          mutation: UPDATE_ORDER,
          variables: { input: { orderId, customerName: 'Omit PaymentMethod Updated' } },
        });

        expect(updateData.updateOrder.customerName).toBe('Omit PaymentMethod Updated');
        expect(updateData.updateOrder.paymentMethod).toBe('CASH');
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 10000);

    test('rejects an explicit null paymentMethod (#506)', async () => {
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Null PaymentMethod Test',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = createData.createOrder.orderId;

      try {
        await expect(
          ownerClient.mutate({
            mutation: UPDATE_ORDER,
            variables: { input: { orderId, paymentMethod: null } },
          })
        ).rejects.toThrow(/paymentMethod cannot be null/);

        const { data: getData } = await ownerClient.query({
          query: GET_ORDER,
          variables: { orderId },
        });
        expect(getData.getOrder.paymentMethod).toBe('CASH');
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 10000);

    test('rejects status on an order that is not a public order', async () => {
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Lifecycle Status Test',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = createData.createOrder.orderId;

      try {
        await expect(
          ownerClient.mutate({
            mutation: UPDATE_ORDER,
            variables: { input: { orderId, status: 'CONFIRMED' } },
          })
        ).rejects.toThrow(/status can only be set on public orders/);

        const { data: getData } = await ownerClient.query({ query: GET_ORDER, variables: { orderId } });
        expect(getData.getOrder.status).toBeNull();
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 10000);

    test('rejects a status value other than CONFIRMED', async () => {
      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Lifecycle Enum Test',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = createData.createOrder.orderId;

      try {
        await expect(
          ownerClient.mutate({
            mutation: UPDATE_ORDER,
            variables: { input: { orderId, status: 'NEW' } },
          })
        ).rejects.toThrow(/Only CONFIRMED can be set on an order status/);
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 10000);
  });

  describe('createOrder payment methods', () => {
    test('creates order with CASH payment method', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Cash Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [{ productId: testProductId, quantity: 1 }],
      };

      const { data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input },
      });

      expect(data.createOrder.paymentMethod).toBe('CASH');
    }, 10000);

    test('creates order with CHECK payment method', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Check Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CHECK',
        lineItems: [{ productId: testProductId, quantity: 1 }],
      };

      const { data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input },
      });

      expect(data.createOrder.paymentMethod).toBe('CHECK');
    }, 10000);

  });

  describe('updateOrder payment methods', () => {
    test('updates order payment method to Cash', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Cash Update Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CHECK',
        lineItems: [{ productId: testProductId, quantity: 1 }],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });
      const orderId = createData.createOrder.orderId;

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_ORDER,
        variables: {
          input: {
            orderId,
            paymentMethod: 'Cash',
          },
        },
      });

      expect(updateData.updateOrder.paymentMethod).toBe('Cash');

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
    }, 10000);

    test('updates order payment method to Check', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Check Update Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [{ productId: testProductId, quantity: 1 }],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });
      const orderId = createData.createOrder.orderId;

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_ORDER,
        variables: {
          input: {
            orderId,
            paymentMethod: 'Check',
          },
        },
      });

      expect(updateData.updateOrder.paymentMethod).toBe('Check');

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
    }, 10000);

    test('updates order payment method to active custom method', async () => {
      const customMethodName = 'Venmo-Update-Test';
      await ownerClient.mutate({
        mutation: CREATE_PAYMENT_METHOD,
        variables: { name: customMethodName },
      });

      try {
        const createInput = {
          profileId: testProfileId,
          campaignId: testCampaignId,
          customerName: 'Custom Update Test',
          orderDate: new Date().toISOString(),
          paymentMethod: 'CASH',
          lineItems: [{ productId: testProductId, quantity: 1 }],
        };

        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: { input: createInput },
        });
        const orderId = createData.createOrder.orderId;

        const { data: updateData } = await ownerClient.mutate({
          mutation: UPDATE_ORDER,
          variables: {
            input: {
              orderId,
              paymentMethod: customMethodName,
            },
          },
        });

        expect(updateData.updateOrder.paymentMethod).toBe(customMethodName);

        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      } finally {
        await ownerClient.mutate({
          mutation: DELETE_PAYMENT_METHOD,
          variables: { name: customMethodName },
        });
      }
    }, 15000);

    test('rejects update to unknown/legacy payment method', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Invalid Update Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [{ productId: testProductId, quantity: 1 }],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });
      const orderId = createData.createOrder.orderId;

      try {
        await expect(
          ownerClient.mutate({
            mutation: UPDATE_ORDER,
            variables: {
              input: {
                orderId,
                paymentMethod: 'NonExistentPaymentMethod-12345',
              },
            },
          })
        ).rejects.toThrow();
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 10000);

    test('rejects update with empty payment method', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Empty Payment Method Update Test',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [{ productId: testProductId, quantity: 1 }],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });
      const orderId = createData.createOrder.orderId;

      try {
        await expect(
          ownerClient.mutate({
            mutation: UPDATE_ORDER,
            variables: {
              input: {
                orderId,
                paymentMethod: '',
              },
            },
          })
        ).rejects.toThrow();
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 10000);

    test('preserves historical payment method when updating other fields after method deletion', async () => {
      const customMethodName = `Zelle-Historical-Update-${Date.now()}`;
      await ownerClient.mutate({
        mutation: CREATE_PAYMENT_METHOD,
        variables: { name: customMethodName },
      });

      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Historical Update Test',
        orderDate: new Date().toISOString(),
        paymentMethod: customMethodName,
        lineItems: [{ productId: testProductId, quantity: 1 }],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });
      const orderId = createData.createOrder.orderId;

      try {
        await ownerClient.mutate({
          mutation: DELETE_PAYMENT_METHOD,
          variables: { name: customMethodName },
        });

        const { data: updateData } = await ownerClient.mutate({
          mutation: UPDATE_ORDER,
          variables: {
            input: {
              orderId,
              customerName: 'Historical Update Test Updated',
            },
          },
        });

        expect(updateData.updateOrder.customerName).toBe('Historical Update Test Updated');
        expect(updateData.updateOrder.paymentMethod).toBe(customMethodName);
      } finally {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 15000);
  });

  describe('createOrder optional fields', () => {
    test('creates order with all optional fields provided', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Full Details Customer',
        customerPhone: '+15551234567',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [{ productId: testProductId, quantity: 2 }],
        notes: 'Test notes for this order',
      };

      const { data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input },
      });

      expect(data.createOrder.customerName).toBe('Full Details Customer');
      expect(data.createOrder.customerPhone).toBe('+15551234567');
    }, 10000);

    test('creates order with optional fields missing', async () => {
      const input = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Minimal Customer',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [{ productId: testProductId, quantity: 1 }],
      };

      const { data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input },
      });

      expect(data.createOrder.customerName).toBe('Minimal Customer');
      expect(data.createOrder.customerPhone).toBeNull();
    }, 10000);
  });

  describe('updateOrder edge cases', () => {
    test('updating order with no changes returns same data', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'No Change Customer',
        customerPhone: '+15559876543',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [{ productId: testProductId, quantity: 3 }],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;
      const originalTotal = createData.createOrder.totalAmount;

      const updateInput = {
        orderId,
      };

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_ORDER,
        variables: { input: updateInput },
      });

      expect(updateData.updateOrder.orderId).toBe(orderId);
      expect(updateData.updateOrder.customerName).toBe('No Change Customer');
      expect(updateData.updateOrder.customerPhone).toBe('+15559876543');
      expect(updateData.updateOrder.totalAmount).toBe(originalTotal);
    }, 10000);

    test('partial update only changes specified fields', async () => {
      const createInput = {
        profileId: testProfileId,
        campaignId: testCampaignId,
        customerName: 'Partial Update Customer',
        customerPhone: '+15551112222',
        orderDate: new Date().toISOString(),
        paymentMethod: 'CASH',
        lineItems: [{ productId: testProductId, quantity: 2 }],
      };

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: { input: createInput },
      });

      const orderId = createData.createOrder.orderId;

      const updateInput = {
        orderId,
        customerName: 'New Customer Name',
      };

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_ORDER,
        variables: { input: updateInput },
      });

      expect(updateData.updateOrder.customerName).toBe('New Customer Name');
      expect(updateData.updateOrder.customerPhone).toBe('+15551112222');
      expect(updateData.updateOrder.paymentMethod).toBe('CASH');
      expect(updateData.updateOrder.lineItems[0].quantity).toBe(2);
    }, 10000);
  });

  describe('Order boundary tests', () => {
    test('order with many line items (boundary testing)', async () => {
      const products = [];
      for (let i = 1; i <= 20; i++) {
        products.push({
          productName: `Product ${i}`,
          description: `Product ${i} description`,
          price: i * 1.5,
          sortOrder: i,
        });
      }

      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: 'Many Products Catalog',
            isPublic: false,
            products: products,
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;
      const productIds = catalogData.createCatalog.products.map((p: { productId: string }) => p.productId);

      const { data: campaignData } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: 'Many Items Campaign',
            campaignYear: 2025,
            startDate: new Date('2025-06-01T00:00:00Z').toISOString(),
            catalogId: catalogId,
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      await new Promise(resolve => setTimeout(resolve, 500));

      const lineItems = productIds.map((productId: string, index: number) => ({
        productId,
        quantity: index + 1,
      }));

      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: campaignId,
            customerName: 'Many Items Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: lineItems,
          },
        },
      });

      expect(orderData.createOrder.lineItems).toHaveLength(20);
      expect(orderData.createOrder.orderId).toBeDefined();
      
      let expectedTotal = 0;
      for (let i = 1; i <= 20; i++) {
        const price = i * 1.5;
        const quantity = i;
        expectedTotal += price * quantity;
      }
      expect(orderData.createOrder.totalAmount).toBe(expectedTotal);

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId: orderData.createOrder.orderId } });
      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId: campaignId } });
      await deleteCatalogWithRetry(ownerClient, catalogId);
    }, 30000);

    test('order with very large quantity', async () => {
      const largeQuantity = 99999;

      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Large Quantity Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CHECK',
            lineItems: [{ productId: testProductId, quantity: largeQuantity }],
          },
        },
      });

      expect(orderData.createOrder.orderId).toBeDefined();
      expect(orderData.createOrder.lineItems[0].quantity).toBe(largeQuantity);
      expect(orderData.createOrder.totalAmount).toBe(largeQuantity * 10.0);

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId: orderData.createOrder.orderId } });
    }, 10000);

    test('order with high precision price calculation', async () => {
      const { data: catalogData } = await ownerClient.mutate({
        mutation: CREATE_CATALOG,
        variables: {
          input: {
            catalogName: 'Precision Price Catalog',
            isPublic: false,
            products: [
              { productName: 'Precision Product', price: 3.33, sortOrder: 1 },
            ],
          },
        },
      });
      const catalogId = catalogData.createCatalog.catalogId;
      const productId = catalogData.createCatalog.products[0].productId;

      const { data: campaignData } = await ownerClient.mutate({
        mutation: CREATE_CAMPAIGN,
        variables: {
          input: {
            profileId: testProfileId,
            campaignName: 'Precision Campaign',
            campaignYear: 2025,
            startDate: new Date('2025-07-01T00:00:00Z').toISOString(),
            catalogId: catalogId,
          },
        },
      });
      const campaignId = campaignData.createCampaign.campaignId;

      await new Promise(resolve => setTimeout(resolve, 500));

      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: campaignId,
            customerName: 'Precision Customer',
            orderDate: new Date().toISOString(),
            paymentMethod: 'Cash',
            lineItems: [{ productId: productId, quantity: 7 }],
          },
        },
      });

      expect(orderData.createOrder.lineItems[0].pricePerUnit).toBe(3.33);
      expect(orderData.createOrder.lineItems[0].quantity).toBe(7);
      expect(orderData.createOrder.lineItems[0].subtotal).toBeCloseTo(23.31, 2);
      expect(orderData.createOrder.totalAmount).toBeCloseTo(23.31, 2);

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId: orderData.createOrder.orderId } });
      await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId: campaignId } });
      await deleteCatalogWithRetry(ownerClient, catalogId);
    }, 15000);

    test('concurrent order creation for same campaign', async () => {
      const orderPromises = Array.from({ length: 5 }, (_, i) =>
        ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: {
            input: {
              profileId: testProfileId,
              campaignId: testCampaignId,
              customerName: `Concurrent Customer ${i + 1}`,
              orderDate: new Date().toISOString(),
              paymentMethod: 'CASH',
              lineItems: [{ productId: testProductId, quantity: i + 1 }],
            },
          },
        })
      );

      const results = await Promise.allSettled(orderPromises);

      const successes = results.filter(r => r.status === 'fulfilled');
      expect(successes.length).toBe(5);

      const orderIds = successes.map(r => (r as PromiseFulfilledResult<any>).value.data.createOrder.orderId);
      const uniqueOrderIds = new Set(orderIds);
      expect(uniqueOrderIds.size).toBe(5);

      for (const orderId of orderIds) {
        await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
      }
    }, 20000);

    test('updating order to reference non-existent product ID', async () => {
      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Invalid Product Test',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      try {
        await ownerClient.mutate({
          mutation: UPDATE_ORDER,
          variables: {
            input: {
              orderId: orderId,
              lineItems: [{ productId: 'NON_EXISTENT_PRODUCT_ID', quantity: 2 }],
            },
          },
        });
      } catch (error) {
        expect((error as Error).message).toMatch(/product|not found|invalid/i);
      }

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
    }, 10000);

    test('removing optional fields from order (set to null) - NOT SUPPORTED', async () => {
      
      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Optional Fields Test',
            customerPhone: '555-123-1234',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const { data: updateData } = await ownerClient.mutate({
        mutation: UPDATE_ORDER,
        variables: {
          input: {
            orderId: orderId,
            customerPhone: null,
          },
        },
      });

      expect(updateData.updateOrder.customerPhone).toBe('+15551231234');

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
    }, 10000);

    test('concurrent updates to same order', async () => {
      const { data: orderData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Concurrent Update Test',
            orderDate: new Date().toISOString(),
            paymentMethod: 'CASH',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = orderData.createOrder.orderId;

      const [result1, result2] = await Promise.allSettled([
        ownerClient.mutate({
          mutation: UPDATE_ORDER,
          variables: {
            input: {
              orderId: orderId,
              customerName: 'Update 1',
            },
          },
        }),
        ownerClient.mutate({
          mutation: UPDATE_ORDER,
          variables: {
            input: {
              orderId: orderId,
              paymentMethod: 'CHECK',
            },
          },
        }),
      ]);

      const successes = [result1, result2].filter(r => r.status === 'fulfilled');
      expect(successes.length).toBeGreaterThanOrEqual(1);

      await ownerClient.mutate({ mutation: DELETE_ORDER, variables: { orderId } });
    }, 10000);
  });

  describe('Payment Method Validation', () => {
    
    test('creates order with valid custom payment method', async () => {
      const customMethodName = 'Venmo-Test-Order';
      await ownerClient.mutate({
        mutation: CREATE_PAYMENT_METHOD,
        variables: { name: customMethodName },
      });

      try {
        const { data } = await ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: {
            input: {
              profileId: testProfileId,
              campaignId: testCampaignId,
              customerName: 'Custom Payment Test',
              orderDate: new Date().toISOString(),
              paymentMethod: customMethodName,
              lineItems: [{ productId: testProductId, quantity: 1 }],
            },
          },
        });

        expect(data.createOrder.orderId).toBeDefined();
        expect(data.createOrder.paymentMethod).toBe(customMethodName);

        await ownerClient.mutate({
          mutation: DELETE_ORDER,
          variables: { orderId: data.createOrder.orderId },
        });
      } finally {
        await ownerClient.mutate({
          mutation: DELETE_PAYMENT_METHOD,
          variables: { name: customMethodName },
        });
      }
    }, 15000);

    test('creates order with Cash (global method)', async () => {
      const { data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Cash Payment Test',
            orderDate: new Date().toISOString(),
            paymentMethod: 'Cash',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });

      expect(data.createOrder.orderId).toBeDefined();
      expect(data.createOrder.paymentMethod).toBe('Cash');

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId: data.createOrder.orderId },
      });
    }, 10000);

    test('creates order with Check (global method)', async () => {
      const { data } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Check Payment Test',
            orderDate: new Date().toISOString(),
            paymentMethod: 'Check',
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });

      expect(data.createOrder.orderId).toBeDefined();
      expect(data.createOrder.paymentMethod).toBe('Check');

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId: data.createOrder.orderId },
      });
    }, 10000);

    test('rejects order with invalid payment method', async () => {
      const invalidMethod = 'NonExistentPaymentMethod-12345';
      
      await expect(
        ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: {
            input: {
              profileId: testProfileId,
              campaignId: testCampaignId,
              customerName: 'Invalid Payment Test',
              orderDate: new Date().toISOString(),
              paymentMethod: invalidMethod,
              lineItems: [{ productId: testProductId, quantity: 1 }],
            },
          },
        })
      ).rejects.toThrow();
    }, 10000);

    test('order query returns payment method name only, no QR URL', async () => {
      const customMethodName = 'PayPal-Test-Query';
      await ownerClient.mutate({
        mutation: CREATE_PAYMENT_METHOD,
        variables: { name: customMethodName },
      });

      try {
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_ORDER,
          variables: {
            input: {
              profileId: testProfileId,
              campaignId: testCampaignId,
              customerName: 'Query QR Test',
              orderDate: new Date().toISOString(),
              paymentMethod: customMethodName,
              lineItems: [{ productId: testProductId, quantity: 1 }],
            },
          },
        });
        const orderId = createData.createOrder.orderId;

        const { data: queryData } = await ownerClient.query({
          query: GET_ORDER,
          variables: { orderId },
          fetchPolicy: 'network-only',
        });

        expect(queryData.getOrder.paymentMethod).toBe(customMethodName);
        expect(queryData.getOrder.paymentMethod).toEqual(expect.any(String));
        expect((queryData.getOrder as Record<string, unknown>).qrCodeUrl).toBeUndefined();

        await ownerClient.mutate({
          mutation: DELETE_ORDER,
          variables: { orderId },
        });
      } finally {
        await ownerClient.mutate({
          mutation: DELETE_PAYMENT_METHOD,
          variables: { name: customMethodName },
        });
      }
    }, 15000);

    test('historical orders unchanged after payment method deletion', async () => {
      const customMethodName = `Zelle-Historical-Test-${Date.now()}`;
      await ownerClient.mutate({
        mutation: CREATE_PAYMENT_METHOD,
        variables: { name: customMethodName },
      });

      const { data: createData } = await ownerClient.mutate({
        mutation: CREATE_ORDER,
        variables: {
          input: {
            profileId: testProfileId,
            campaignId: testCampaignId,
            customerName: 'Historical Order Test',
            orderDate: new Date().toISOString(),
            paymentMethod: customMethodName,
            lineItems: [{ productId: testProductId, quantity: 1 }],
          },
        },
      });
      const orderId = createData.createOrder.orderId;

      await ownerClient.mutate({
        mutation: DELETE_PAYMENT_METHOD,
        variables: { name: customMethodName },
      });

      const { data: queryData } = await ownerClient.query({
        query: GET_ORDER,
        variables: { orderId },
        fetchPolicy: 'network-only',
      });

      expect(queryData.getOrder.paymentMethod).toBe(customMethodName);
      expect(queryData.getOrder.customerName).toBe('Historical Order Test');

      await ownerClient.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId },
      });
    }, 15000);
  });
});
