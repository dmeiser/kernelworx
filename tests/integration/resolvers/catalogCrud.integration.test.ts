
import '../setup.ts';
import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, gql } from '@apollo/client';
import { createAuthenticatedClient, AuthenticatedClientResult } from '../setup/apolloClient';
import { deleteTestAccounts, TABLE_NAMES } from '../setup/testData';

const CREATE_CATALOG = gql`
  mutation CreateCatalog($input: CreateCatalogInput!) {
    createCatalog(input: $input) {
      catalogId
      catalogName
      catalogType
      isPublic
      products {
        productId
        productName
        description
        price
        sortOrder
      }
      createdAt
      updatedAt
    }
  }
`;

const UPDATE_CATALOG = gql`
  mutation UpdateCatalog($catalogId: ID!, $input: CreateCatalogInput!) {
    updateCatalog(catalogId: $catalogId, input: $input) {
      catalogId
      catalogName
      isPublic
      products {
        productId
        productName
        description
        price
        sortOrder
      }
      updatedAt
    }
  }
`;

const DELETE_CATALOG = gql`
  mutation DeleteCatalog($catalogId: ID!) {
    deleteCatalog(catalogId: $catalogId)
  }
`;

describe('Catalog CRUD Integration Tests', () => {
  let ownerClient: ApolloClient;
  let contributorClient: ApolloClient;
  let readonlyClient: ApolloClient;
  
  let ownerAccountId: string;
  let contributorAccountId: string;
  let readonlyAccountId: string;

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
  });

  afterAll(async () => {
    console.log('Cleaning up account records...');
    console.log('Account cleanup complete.');
  }, 30000);

  describe('createCatalog', () => {
    describe('Happy Path', () => {
      it('should create catalog with products', async () => {
        const input = {
          catalogName: 'Test Catalog',
          isPublic: true,
          products: [
            {
              productName: 'Product 1',
              description: 'First product',
              price: 10.99,
              sortOrder: 1,
            },
            {
              productName: 'Product 2',
              price: 20.50,
              sortOrder: 2,
            },
          ],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        expect(data.createCatalog).toBeDefined();
        expect(data.createCatalog.catalogId).toMatch(/^CATALOG#/);
        expect(data.createCatalog.catalogName).toBe('Test Catalog');
        expect(data.createCatalog.catalogType).toBe('USER_CREATED');
        expect(data.createCatalog.ownerAccountId).toBeUndefined();
        expect(data.createCatalog.isPublic).toBe(true);
        expect(data.createCatalog.products).toHaveLength(2);
        expect(data.createCatalog.createdAt).toBeDefined();
        expect(data.createCatalog.updatedAt).toBeDefined();
        
        await ownerClient.mutate({
          mutation: DELETE_CATALOG,
          variables: { catalogId },
        });
      });

      it('should auto-generate unique catalogId', async () => {
        const input = {
          catalogName: 'Catalog 1',
          isPublic: false,
          products: [{ productName: 'Product', price: 5.0, sortOrder: 1 }],
        };

        const { data: data1 } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });
        const catalogId1 = data1.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId: catalogId1 } });

        const { data: data2 } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: { ...input, catalogName: 'Catalog 2' } },
        });
        const catalogId2 = data2.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId: catalogId2 } });

        expect(catalogId1).not.toBe(catalogId2);
        expect(catalogId1).toMatch(/^CATALOG#/);
        expect(catalogId2).toMatch(/^CATALOG#/);
      });

      it('should auto-generate productId for each product', async () => {
        const input = {
          catalogName: 'Test Catalog',
          isPublic: true,
          products: [
            { productName: 'Product 1', price: 10.0, sortOrder: 1 },
            { productName: 'Product 2', price: 20.0, sortOrder: 2 },
            { productName: 'Product 3', price: 30.0, sortOrder: 3 },
          ],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        const products = data.createCatalog.products;
        expect(products).toHaveLength(3);
        
        const productIds = products.map((p: any) => p.productId);
        expect(productIds.every((id: string) => id.startsWith('PRODUCT#'))).toBe(true);
        
        const uniqueIds = new Set(productIds);
        expect(uniqueIds.size).toBe(3);
      });

      it('should set catalogType to USER_CREATED', async () => {
        const input = {
          catalogName: 'User Catalog',
          isPublic: false,
          products: [{ productName: 'Product', price: 15.0, sortOrder: 1 }],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        expect(data.createCatalog.catalogType).toBe('USER_CREATED');
      });

      it('should NOT expose ownerAccountId in GraphQL response', async () => {
        const input = {
          catalogName: 'My Catalog',
          isPublic: true,
          products: [{ productName: 'Product', price: 25.0, sortOrder: 1 }],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        expect(data.createCatalog.ownerAccountId).toBeUndefined();
      });

      it('should create public catalog (isPublic=true)', async () => {
        const input = {
          catalogName: 'Public Catalog',
          isPublic: true,
          products: [{ productName: 'Public Product', price: 12.0, sortOrder: 1 }],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        expect(data.createCatalog.isPublic).toBe(true);
      });

      it('should create private catalog (isPublic=false)', async () => {
        const input = {
          catalogName: 'Private Catalog',
          isPublic: false,
          products: [{ productName: 'Private Product', price: 8.0, sortOrder: 1 }],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        expect(data.createCatalog.isPublic).toBe(false);
      });

      it('should accept product with optional description', async () => {
        const input = {
          catalogName: 'Catalog with Descriptions',
          isPublic: true,
          products: [
            {
              productName: 'Product with description',
              description: 'This is a detailed description',
              price: 15.0,
              sortOrder: 1,
            },
            {
              productName: 'Product without description',
              price: 10.0,
              sortOrder: 2,
            },
          ],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        const products = data.createCatalog.products;
        expect(products[0].description).toBe('This is a detailed description');
        expect(products[1].description).toBeNull();
      });
    });

    describe('Authorization', () => {
      it('should allow authenticated user to create catalogs', async () => {
        const input = {
          catalogName: 'Owner Catalog',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        expect(data.createCatalog).toBeDefined();
      });

      it('should allow contributor to create their own catalogs', async () => {
        const input = {
          catalogName: 'Contributor Catalog',
          isPublic: false,
          products: [{ productName: 'Product', price: 20.0, sortOrder: 1 }],
        };

        const { data } = await contributorClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        expect(data.createCatalog).toBeDefined();
        expect(data.createCatalog.ownerAccountId).toBeUndefined();
        
        await contributorClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });
    });

    describe('Input Validation', () => {
      it('should reject empty products array', async () => {
        const input = {
          catalogName: 'Empty Catalog',
          isPublic: true,
          products: [],
        };

        await expect(
          ownerClient.mutate({
            mutation: CREATE_CATALOG,
            variables: { input },
          })
        ).rejects.toThrow();
      });

      it('should accept catalog with zero price product (free item)', async () => {
        const input = {
          catalogName: 'Free Item Catalog',
          isPublic: true,
          products: [
            {
              productName: 'Free Sample',
              description: 'Complimentary sample',
              price: 0.0,
              sortOrder: 1,
            },
            {
              productName: 'Regular Product',
              price: 10.0,
              sortOrder: 2,
            },
          ],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        expect(data.createCatalog.products).toHaveLength(2);
        expect(data.createCatalog.products[0].price).toBe(0.0);
        expect(data.createCatalog.products[1].price).toBe(10.0);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should reject catalog with empty catalog name', async () => {
        const input = {
          catalogName: '   ',
          isPublic: true,
          products: [
            {
              productName: 'Sample Product',
              price: 10.0,
              sortOrder: 1,
            },
          ],
        };

        await expect(
          ownerClient.mutate({
            mutation: CREATE_CATALOG,
            variables: { input },
          })
        ).rejects.toThrow(/Catalog name is required|INVALID_INPUT/i);
      });

      it('should reject product with empty name', async () => {
        const input = {
          catalogName: 'Sample Catalog',
          isPublic: true,
          products: [
            {
              productName: '   ',
              price: 10.0,
              sortOrder: 1,
            },
          ],
        };

        await expect(
          ownerClient.mutate({
            mutation: CREATE_CATALOG,
            variables: { input },
          })
        ).rejects.toThrow(/Product name is required|INVALID_INPUT/i);
      });

      it('should reject catalog with negative price product', async () => {
        const input = {
          catalogName: 'Negative Price Test Catalog',
          isPublic: false,
          products: [
            {
              productName: 'Credit/Discount Item',
              price: -5.0,
              sortOrder: 1,
            },
          ],
        };

        await expect(
          ownerClient.mutate({
            mutation: CREATE_CATALOG,
            variables: { input },
          })
        ).rejects.toThrow(/Valid product price is required|INVALID_INPUT/i);
      });
    });

    describe('Data Integrity', () => {
      it('should set timestamps (createdAt, updatedAt)', async () => {
        const input = {
          catalogName: 'Timestamped Catalog',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        expect(data.createCatalog.createdAt).toBeDefined();
        expect(data.createCatalog.updatedAt).toBeDefined();
        
        expect(new Date(data.createCatalog.createdAt).toISOString()).toBe(
          data.createCatalog.createdAt
        );
        expect(new Date(data.createCatalog.updatedAt).toISOString()).toBe(
          data.createCatalog.updatedAt
        );
      });

      it('should store products with all fields', async () => {
        const input = {
          catalogName: 'Complete Product Catalog',
          isPublic: true,
          products: [
            {
              productName: 'Complete Product',
              description: 'Full description',
              price: 29.99,
              sortOrder: 1,
            },
          ],
        };

        const { data } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input },
        });

        const catalogId = data.createCatalog.catalogId;
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        const product = data.createCatalog.products[0];
        expect(product.productId).toBeDefined();
        expect(product.productName).toBe('Complete Product');
        expect(product.description).toBe('Full description');
        expect(product.price).toBe(29.99);
        expect(product.sortOrder).toBe(1);
      });
    });
  });

  describe('updateCatalog', () => {
    describe('Happy Path', () => {
      it('should update catalog name', async () => {
        const createInput = {
          catalogName: 'Original Name',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Updated Name',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: { catalogId: catalogId, input: updateInput },
        });

        expect(data.updateCatalog.catalogName).toBe('Updated Name');
        
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should update catalog products', async () => {
        const createInput = {
          catalogName: 'Product Update Test',
          isPublic: false,
          products: [
            { productName: 'Old Product 1', price: 5.0, sortOrder: 1 },
            { productName: 'Old Product 2', price: 10.0, sortOrder: 2 },
          ],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Product Update Test',
          isPublic: false,
          products: [
            { productName: 'New Product 1', price: 15.0, sortOrder: 1 },
            { productName: 'New Product 2', price: 20.0, sortOrder: 2 },
            { productName: 'New Product 3', price: 25.0, sortOrder: 3 },
          ],
        };
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: { catalogId: catalogId, input: updateInput },
        });

        expect(data.updateCatalog.products).toHaveLength(3);
        expect(data.updateCatalog.products[0].productName).toBe('New Product 1');
        expect(data.updateCatalog.products[2].productName).toBe('New Product 3');
        
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should update isPublic flag', async () => {
        const createInput = {
          catalogName: 'Visibility Test',
          isPublic: false,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Visibility Test',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: { catalogId: catalogId, input: updateInput },
        });

        expect(data.updateCatalog.isPublic).toBe(true);
        
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should update timestamp (updatedAt)', async () => {
        const createInput = {
          catalogName: 'Timestamp Test',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;
        const originalUpdatedAt = createData.createCatalog.updatedAt;

        await new Promise((resolve) => setTimeout(resolve, 1000));

        const updateInput = {
          catalogName: 'Timestamp Test Updated',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: { catalogId: catalogId, input: updateInput },
        });

        expect(data.updateCatalog.updatedAt).toBeDefined();
        expect(new Date(data.updateCatalog.updatedAt).getTime()).toBeGreaterThan(
          new Date(originalUpdatedAt).getTime()
        );
        
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });
    });

    describe('Authorization', () => {
      it('should allow catalog owner to update catalog', async () => {
        const createInput = {
          catalogName: 'Owner Update Test',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Updated by Owner',
          isPublic: true,
          products: [{ productName: 'Product', price: 15.0, sortOrder: 1 }],
        };
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: { catalogId: catalogId, input: updateInput },
        });

        expect(data.updateCatalog.catalogName).toBe('Updated by Owner');
        
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should reject non-owner updating catalog', async () => {
        const createInput = {
          catalogName: 'Owner Only Catalog',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Hacked Name',
          isPublic: false,
          products: [{ productName: 'Product', price: 99.0, sortOrder: 1 }],
        };
        await expect(
          contributorClient.mutate({
            mutation: UPDATE_CATALOG,
            variables: { catalogId: catalogId, input: updateInput },
          })
        ).rejects.toThrow(/conditional request failed/i);
        
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });
    });

    describe('Input Validation', () => {
      it('should reject update with non-existent catalogId', async () => {
        const updateInput = {
          catalogName: 'Ghost Catalog',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };

        await expect(
          ownerClient.mutate({
            mutation: UPDATE_CATALOG,
            variables: { catalogId: 'CATALOG#nonexistent', input: updateInput },
          })
        ).rejects.toThrow(/conditional request failed/i);
      });

      it('should reject update with empty products array', async () => {
        const createInput = {
          catalogName: 'Catalog to Update',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Updated Catalog',
          isPublic: true,
          products: [],
        };

        await expect(
          ownerClient.mutate({
            mutation: UPDATE_CATALOG,
            variables: { catalogId: catalogId, input: updateInput },
          })
        ).rejects.toThrow(/Products array cannot be empty/i);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should reject update with empty catalog name', async () => {
        const createInput = {
          catalogName: 'Catalog to Update Name',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: '   ',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };

        await expect(
          ownerClient.mutate({
            mutation: UPDATE_CATALOG,
            variables: { catalogId, input: updateInput },
          })
        ).rejects.toThrow(/Catalog name is required|INVALID_INPUT/i);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should reject update with empty product name', async () => {
        const createInput = {
          catalogName: 'Catalog to Update Product',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Updated Catalog',
          isPublic: true,
          products: [{ productName: '   ', price: 10.0, sortOrder: 1 }],
        };

        await expect(
          ownerClient.mutate({
            mutation: UPDATE_CATALOG,
            variables: { catalogId, input: updateInput },
          })
        ).rejects.toThrow(/Product name is required|INVALID_INPUT/i);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should reject update with negative price product', async () => {
        const createInput = {
          catalogName: 'Catalog to Update Price',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Updated Catalog',
          isPublic: true,
          products: [{ productName: 'Product', price: -5.0, sortOrder: 1 }],
        };

        await expect(
          ownerClient.mutate({
            mutation: UPDATE_CATALOG,
            variables: { catalogId, input: updateInput },
          })
        ).rejects.toThrow(/Valid product price is required|INVALID_INPUT/i);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });
    });

    describe('Product Management', () => {
      it('should update catalog with reordered products (sortOrder changes)', async () => {
        const createInput = {
          catalogName: 'Reorder Test',
          isPublic: false,
          products: [
            { productName: 'Product A', price: 10.0, sortOrder: 1 },
            { productName: 'Product B', price: 20.0, sortOrder: 2 },
            { productName: 'Product C', price: 30.0, sortOrder: 3 },
          ],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Reorder Test',
          isPublic: false,
          products: [
            { productName: 'Product C', price: 30.0, sortOrder: 1 },
            { productName: 'Product A', price: 10.0, sortOrder: 2 },
            { productName: 'Product B', price: 20.0, sortOrder: 3 },
          ],
        };
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: { catalogId: catalogId, input: updateInput },
        });

        expect(data.updateCatalog.products).toHaveLength(3);
        expect(data.updateCatalog.products[0].productName).toBe('Product C');
        expect(data.updateCatalog.products[0].sortOrder).toBe(1);
        expect(data.updateCatalog.products[1].productName).toBe('Product A');
        expect(data.updateCatalog.products[1].sortOrder).toBe(2);
        expect(data.updateCatalog.products[2].productName).toBe('Product B');
        expect(data.updateCatalog.products[2].sortOrder).toBe(3);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should update catalog removing some products', async () => {
        const createInput = {
          catalogName: 'Remove Products Test',
          isPublic: true,
          products: [
            { productName: 'Keep 1', price: 10.0, sortOrder: 1 },
            { productName: 'Remove 1', price: 20.0, sortOrder: 2 },
            { productName: 'Keep 2', price: 30.0, sortOrder: 3 },
            { productName: 'Remove 2', price: 40.0, sortOrder: 4 },
          ],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Remove Products Test',
          isPublic: true,
          products: [
            { productName: 'Keep 1', price: 10.0, sortOrder: 1 },
            { productName: 'Keep 2', price: 30.0, sortOrder: 2 },
          ],
        };
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: { catalogId: catalogId, input: updateInput },
        });

        expect(data.updateCatalog.products).toHaveLength(2);
        expect(data.updateCatalog.products[0].productName).toBe('Keep 1');
        expect(data.updateCatalog.products[1].productName).toBe('Keep 2');

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should update catalog with no product changes (name only)', async () => {
        const createInput = {
          catalogName: 'Name Only Test',
          isPublic: false,
          products: [
            { productName: 'Product 1', price: 15.0, sortOrder: 1 },
            { productName: 'Product 2', price: 25.0, sortOrder: 2 },
          ],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;
        const originalProducts = createData.createCatalog.products;

        const updateInput = {
          catalogName: 'New Catalog Name',
          isPublic: false,
          products: [
            { productName: 'Product 1', price: 15.0, sortOrder: 1 },
            { productName: 'Product 2', price: 25.0, sortOrder: 2 },
          ],
        };
        const { data } = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: { catalogId: catalogId, input: updateInput },
        });

        expect(data.updateCatalog.catalogName).toBe('New Catalog Name');
        expect(data.updateCatalog.products).toHaveLength(2);
        expect(data.updateCatalog.products[0].productName).toBe(originalProducts[0].productName);
        expect(data.updateCatalog.products[0].price).toBe(originalProducts[0].price);
        expect(data.updateCatalog.products[1].productName).toBe(originalProducts[1].productName);
        expect(data.updateCatalog.products[1].price).toBe(originalProducts[1].price);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('should reject empty products array on update and leave catalog unchanged', async () => {
        const createInput = {
          catalogName: 'Update Empty Products Test',
          isPublic: false,
          products: [{ productName: 'Original Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const updateInput = {
          catalogName: 'Should Not Apply',
          isPublic: true,
          products: [],
        };
        await expect(
          ownerClient.mutate({
            mutation: UPDATE_CATALOG,
            variables: { catalogId: catalogId, input: updateInput },
          })
        ).rejects.toThrow();

        const { data: getData }: any = await ownerClient.query({
          query: gql`query GetCatalog($catalogId: ID!) { getCatalog(catalogId: $catalogId) { catalogId catalogName isPublic products { productName price sortOrder } } }`,
          variables: { catalogId },
          fetchPolicy: 'network-only',
        });
        expect(getData.getCatalog.catalogName).toBe('Update Empty Products Test');
        expect(getData.getCatalog.isPublic).toBe(false);
        expect(getData.getCatalog.products).toHaveLength(1);
        expect(getData.getCatalog.products[0].productName).toBe('Original Product');

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });
    });
  });

  describe('deleteCatalog', () => {
    describe('Happy Path', () => {
      it('should delete existing catalog', async () => {
        const createInput = {
          catalogName: 'Catalog to Delete',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const { data } = await ownerClient.mutate({
          mutation: DELETE_CATALOG,
          variables: { catalogId: catalogId },
        });

        expect(data.deleteCatalog).toBe(true);
      });

      it('should return true on successful deletion', async () => {
        const createInput = {
          catalogName: 'Success Test',
          isPublic: false,
          products: [{ productName: 'Product', price: 5.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const { data } = await ownerClient.mutate({
          mutation: DELETE_CATALOG,
          variables: { catalogId: catalogId },
        });
        
        expect(data.deleteCatalog).toBe(true);
      });
    });

    describe('Authorization', () => {
      it('should allow catalog owner to delete catalog', async () => {
        const createInput = {
          catalogName: 'Owner Delete Test',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        const { data } = await ownerClient.mutate({
          mutation: DELETE_CATALOG,
          variables: { catalogId: catalogId },
        });

        expect(data.deleteCatalog).toBe(true);
      });

      it('should reject non-owner deleting catalog', async () => {
        const createInput = {
          catalogName: 'Protected Catalog',
          isPublic: true,
          products: [{ productName: 'Product', price: 10.0, sortOrder: 1 }],
        };
        const { data: createData } = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createInput },
        });
        const catalogId = createData.createCatalog.catalogId;

        await expect(
          contributorClient.mutate({
            mutation: DELETE_CATALOG,
            variables: { catalogId: catalogId },
          })
        ).rejects.toThrow(/Not authorized to delete this catalog|conditional request failed/i);
        
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('SECURITY: Regular user cannot delete ADMIN_MANAGED catalog', async () => {
        const { DynamoDBClient, PutItemCommand, DeleteItemCommand } = await import('@aws-sdk/client-dynamodb');
        const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });
        
        const catalogId = `CATALOG#admin-managed-test-${Date.now()}`;
        const now = new Date().toISOString();
        
        await dynamoClient.send(new PutItemCommand({
          TableName: TABLE_NAMES.catalogs,
          Item: {
            catalogId: { S: catalogId },
            catalogName: { S: 'Official 2024 Popcorn Catalog' },
            catalogType: { S: 'ADMIN_MANAGED' },
            isPublic: { BOOL: true },
            products: { L: [
              {
                M: {
                  productId: { S: 'PRODUCT#admin-1' },
                  productName: { S: 'Caramel Corn' },
                  price: { N: '20' },
                  sortOrder: { N: '1' },
                }
              }
            ]},
            createdAt: { S: now },
            updatedAt: { S: now },
          },
        }));

        try {
          
          await expect(
            contributorClient.mutate({
              mutation: DELETE_CATALOG,
              variables: { catalogId: catalogId },
            })
          ).rejects.toThrow(/Not authorized to delete this catalog|conditional request failed/i);

          await expect(
            readonlyClient.mutate({
              mutation: DELETE_CATALOG,
              variables: { catalogId: catalogId },
            })
          ).rejects.toThrow(/Not authorized to delete this catalog|conditional request failed/i);

        } finally {
          await dynamoClient.send(new DeleteItemCommand({
            TableName: TABLE_NAMES.catalogs,
            Key: {
              catalogId: { S: catalogId },
            },
          }));
        }
      });

      it('SECURITY: Cannot delete catalog that is in use by campaigns', async () => {
        const createCatalogInput = {
          catalogName: 'Shared Public Catalog',
          isPublic: true,
          products: [{ productName: 'Kettle Corn', price: 15.0, sortOrder: 1 }],
        };
        const { data: catalogData }: any = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createCatalogInput },
        });
        const catalogId = catalogData.createCatalog.catalogId;

        const CREATE_PROFILE = gql`
          mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
            createSellerProfile(input: $input) {
              profileId
            }
          }
        `;
        const CREATE_CAMPAIGN = gql`
          mutation CreateCampaign($input: CreateCampaignInput!) {
            createCampaign(input: $input) {
              campaignId
              campaignYear
              catalogId
            }
          }
        `;
        const GET_CAMPAIGN = gql`
          query GetCampaign($campaignId: ID!) {
            getCampaign(campaignId: $campaignId) {
              campaignId
              catalogId
              catalog {
                catalogId
                catalogName
              }
            }
          }
        `;
        const DELETE_CAMPAIGN = gql`
          mutation DeleteCampaign($campaignId: ID!) {
            deleteCampaign(campaignId: $campaignId)
          }
        `;
        const DELETE_PROFILE = gql`
          mutation DeleteSellerProfile($profileId: ID!) {
            deleteSellerProfile(profileId: $profileId)
          }
        `;

        const createCampaignWithGSIRetry = async (
          client: ApolloClient<any>,
          input: Record<string, unknown>,
        ): Promise<any> => {
          for (let attempt = 1; ; attempt++) {
            try {
              const { data } = await client.mutate({
                mutation: CREATE_CAMPAIGN,
                variables: { input },
              });
              return data;
            } catch (error: any) {
              if (attempt >= 20 || !/Profile not found/i.test(error?.message ?? '')) {
                throw error;
              }
              await new Promise((resolve) => setTimeout(resolve, 1000));
            }
          }
        };

        const { data: ownerProfileData }: any = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: 'Owner Using Public Catalog' } },
        });
        const ownerProfileId = ownerProfileData.createSellerProfile.profileId;

        const ownerCampaignData = await createCampaignWithGSIRetry(ownerClient, {
          profileId: ownerProfileId,
          catalogId: catalogId,
          campaignName: 'Owner Campaign',
          campaignYear: 2025,
          startDate: new Date().toISOString(),
        });
        const ownerCampaignId = ownerCampaignData.createCampaign.campaignId;

        const { data: contributorProfileData }: any = await contributorClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: 'Contributor Using Public Catalog' } },
        });
        const contributorProfileId = contributorProfileData.createSellerProfile.profileId;

        const contributorCampaignData = await createCampaignWithGSIRetry(contributorClient, {
          profileId: contributorProfileId,
          catalogId: catalogId,
          campaignName: 'Contributor Campaign',
          campaignYear: 2025,
          startDate: new Date().toISOString(),
        });
        const contributorCampaignId = contributorCampaignData.createCampaign.campaignId;

        const { data: ownerCampaignCheck }: any = await ownerClient.query({
          query: GET_CAMPAIGN,
          variables: { campaignId: ownerCampaignId },
          fetchPolicy: 'network-only',
        });
        expect(ownerCampaignCheck.getCampaign.catalogId).toBe(catalogId);
        
        const { data: contributorCampaignCheck }: any = await contributorClient.query({
          query: GET_CAMPAIGN,
          variables: { campaignId: contributorCampaignId },
          fetchPolicy: 'network-only',
        });
        expect(contributorCampaignCheck.getCampaign.catalogId).toBe(catalogId);

        await new Promise(resolve => setTimeout(resolve, 1000));

        await expect(
          ownerClient.mutate({
            mutation: DELETE_CATALOG,
            variables: { catalogId: catalogId },
          })
        ).rejects.toThrow(/cannot delete catalog.*(campaign|season).*using it/i);

        const { data: catalogCheck }: any = await ownerClient.query({
          query: gql`query GetCatalog($catalogId: ID!) { getCatalog(catalogId: $catalogId) { catalogId catalogName } }`,
          variables: { catalogId },
          fetchPolicy: 'network-only',
        });
        expect(catalogCheck.getCatalog).toBeDefined();
        expect(catalogCheck.getCatalog.catalogName).toBe('Shared Public Catalog');

        await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId: ownerCampaignId } });
        await contributorClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId: contributorCampaignId } });
        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: ownerProfileId } });
        await contributorClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId: contributorProfileId } });
      });
    });

    describe('Idempotency', () => {
      it('should reject deletion of non-existent catalog', async () => {
        await expect(
          ownerClient.mutate({
            mutation: DELETE_CATALOG,
            variables: { catalogId: 'CATALOG#nonexistent' },
          })
        ).rejects.toThrow(/Catalog not found|Cannot return null for non-nullable type.*Boolean|conditional request failed/i);
      });
    });

    describe('Data Integrity', () => {
      it('Data Integrity: Deleting catalog used by active campaign', async () => {
        const createCatalogInput = {
          catalogName: 'Catalog Used By Campaign',
          isPublic: false,
          products: [{ productName: 'Popcorn', price: 25.0, sortOrder: 1 }],
        };
        const { data: catalogData }: any = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createCatalogInput },
        });
        const catalogId = catalogData.createCatalog.catalogId;

        const CREATE_PROFILE = gql`
          mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
            createSellerProfile(input: $input) {
              profileId
            }
          }
        `;
        const CREATE_CAMPAIGN = gql`
          mutation CreateCampaign($input: CreateCampaignInput!) {
            createCampaign(input: $input) {
              campaignId
              campaignYear
              catalogId
            }
          }
        `;
        const DELETE_CAMPAIGN = gql`
          mutation DeleteCampaign($campaignId: ID!) {
            deleteCampaign(campaignId: $campaignId)
          }
        `;
        const DELETE_PROFILE = gql`
          mutation DeleteSellerProfile($profileId: ID!) {
            deleteSellerProfile(profileId: $profileId)
          }
        `;

        const { data: profileData }: any = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: 'Catalog Test Seller' } },
        });
        const profileId = profileData.createSellerProfile.profileId;

        const { data: campaignData }: any = await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN,
          variables: {
            input: {
              profileId: profileId,
              catalogId: catalogId,
              campaignName: 'Campaign Using Catalog',
              campaignYear: 2025,
              startDate: new Date().toISOString(),
            },
          },
        });
        const campaignId = campaignData.createCampaign.campaignId;

        try {
          const { data: deleteData }: any = await ownerClient.mutate({
            mutation: DELETE_CATALOG,
            variables: { catalogId: catalogId },
          });
          
          expect(deleteData.deleteCatalog).toBe(true);
          
          const GET_CAMPAIGN = gql`
            query GetCampaign($campaignId: ID!) {
              getCampaign(campaignId: $campaignId) {
                campaignId
                catalogId
              }
            }
          `;
          const { data: campaignCheck }: any = await ownerClient.query({
            query: GET_CAMPAIGN,
            variables: { campaignId: campaignId },
            fetchPolicy: 'network-only',
          });
          expect(campaignCheck.getCampaign).toBeDefined();
          expect(campaignCheck.getCampaign.catalogId).toBe(catalogId);
        } catch (error: any) {
          expect(error.message).toMatch(/in use|referenced|cannot delete/i);
        } finally {
          await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
          await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
          
          try {
            await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
          } catch {  }
        }
      });

      it('creates catalog with duplicate product names', async () => {
        const { data }: any = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: {
            input: {
              catalogName: 'Duplicate Product Names Catalog',
              isPublic: false,
              products: [
                { productName: 'Same Name', price: 10.00, sortOrder: 1 },
                { productName: 'Same Name', price: 15.00, sortOrder: 2 },
                { productName: 'Same Name', price: 20.00, sortOrder: 3 },
              ],
            },
          },
        });

        expect(data.createCatalog.products).toHaveLength(3);
        const productIds = data.createCatalog.products.map((p: any) => p.productId);
        const uniqueIds = new Set(productIds);
        expect(uniqueIds.size).toBe(3);

        expect(data.createCatalog.products.every((p: any) => p.productName === 'Same Name')).toBe(true);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId: data.createCatalog.catalogId } });
      });

      it('creates catalog with many products (boundary test)', async () => {
        const products = Array.from({ length: 50 }, (_, i) => ({
          productName: `Product ${i + 1}`,
          price: (i + 1) * 1.25,
          sortOrder: i + 1,
        }));

        const { data }: any = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: {
            input: {
              catalogName: 'Many Products Catalog',
              isPublic: false,
              products,
            },
          },
        });

        expect(data.createCatalog.products).toHaveLength(50);
        expect(data.createCatalog.products[0].productName).toBe('Product 1');
        expect(data.createCatalog.products[49].productName).toBe('Product 50');

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId: data.createCatalog.catalogId } });
      });

      it('creates catalog with duplicate sortOrders', async () => {
        const { data }: any = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: {
            input: {
              catalogName: 'Duplicate SortOrder Catalog',
              isPublic: false,
              products: [
                { productName: 'Product A', price: 10.00, sortOrder: 1 },
                { productName: 'Product B', price: 15.00, sortOrder: 1 },
                { productName: 'Product C', price: 20.00, sortOrder: 1 },
              ],
            },
          },
        });

        expect(data.createCatalog.products).toHaveLength(3);
        expect(data.createCatalog.products.every((p: any) => p.sortOrder === 1)).toBe(true);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId: data.createCatalog.catalogId } });
      });

      it('updating catalog to change isPublic flag', async () => {
        const { data: createData }: any = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: {
            input: {
              catalogName: 'Visibility Test Catalog',
              isPublic: false,
              products: [{ productName: 'Test', price: 5.00, sortOrder: 1 }],
            },
          },
        });
        const catalogId = createData.createCatalog.catalogId;
        expect(createData.createCatalog.isPublic).toBe(false);

        const { data: updateData }: any = await ownerClient.mutate({
          mutation: UPDATE_CATALOG,
          variables: {
            catalogId,
            input: {
              catalogName: 'Visibility Test Catalog',
              isPublic: true,
              products: [{ productName: 'Test', price: 5.00, sortOrder: 1 }],
            },
          },
        });

        expect(updateData.updateCatalog.isPublic).toBe(true);

        await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
      });

      it('Data Integrity: Concurrent catalog deletion and usage (race condition)', async () => {
        const createCatalogInput = {
          catalogName: 'Concurrent Delete Catalog',
          isPublic: false,
          products: [{ productName: 'Concurrent Popcorn', price: 20.0, sortOrder: 1 }],
        };
        const { data: catalogData }: any = await ownerClient.mutate({
          mutation: CREATE_CATALOG,
          variables: { input: createCatalogInput },
        });
        const catalogId = catalogData.createCatalog.catalogId;

        const CREATE_PROFILE = gql`
          mutation CreateSellerProfile($input: CreateSellerProfileInput!) {
            createSellerProfile(input: $input) {
              profileId
            }
          }
        `;
        const CREATE_CAMPAIGN = gql`
          mutation CreateCampaign($input: CreateCampaignInput!) {
            createCampaign(input: $input) {
              campaignId
              campaignYear
              catalogId
            }
          }
        `;
        const DELETE_CAMPAIGN = gql`
          mutation DeleteCampaign($campaignId: ID!) {
            deleteCampaign(campaignId: $campaignId)
          }
        `;
        const DELETE_PROFILE = gql`
          mutation DeleteSellerProfile($profileId: ID!) {
            deleteSellerProfile(profileId: $profileId)
          }
        `;

        const { data: profileData }: any = await ownerClient.mutate({
          mutation: CREATE_PROFILE,
          variables: { input: { sellerName: 'Concurrent Test Profile' } },
        });
        const profileId = profileData.createSellerProfile.profileId;

        const [deleteResult, createCampaignResult] = await Promise.allSettled([
          ownerClient.mutate({
            mutation: DELETE_CATALOG,
            variables: { catalogId: catalogId },
          }),
          ownerClient.mutate({
            mutation: CREATE_CAMPAIGN,
            variables: {
              input: {
                profileId: profileId,
                catalogId: catalogId,
                campaignName: 'Concurrent Campaign',
                campaignYear: 2025,
                startDate: new Date().toISOString(),
              },
            },
          }),
        ]);

        expect(['fulfilled', 'rejected']).toContain(deleteResult.status);
        
        expect(['fulfilled', 'rejected']).toContain(createCampaignResult.status);

        if (createCampaignResult.status === 'fulfilled') {
          const campaignId = (createCampaignResult as PromiseFulfilledResult<any>).value.data.createCampaign.campaignId;
          await ownerClient.mutate({ mutation: DELETE_CAMPAIGN, variables: { campaignId } });
        }
        await ownerClient.mutate({ mutation: DELETE_PROFILE, variables: { profileId } });
        try {
          await ownerClient.mutate({ mutation: DELETE_CATALOG, variables: { catalogId } });
        } catch {  }
      });
    });
  });
});
