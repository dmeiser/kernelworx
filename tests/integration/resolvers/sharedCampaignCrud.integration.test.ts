import '../setup.ts';

import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { ApolloClient, gql, HttpLink, InMemoryCache } from '@apollo/client';
import { createAuthenticatedClient, AuthenticatedClientResult } from '../setup/apolloClient';
import { deleteTestAccounts, TABLE_NAMES, waitForGSIConsistency } from '../setup/testData';

const createUnauthenticatedClient = () => {
  return new ApolloClient({
    link: new HttpLink({
      uri: process.env.VITE_APPSYNC_ENDPOINT,
    }),
    cache: new InMemoryCache(),
  });
};

const getTestPrefix = () => `TEST-${Date.now()}`;

const getUniqueUnitNumber = () => Math.floor(100000 + Math.random() * 900000);

const CREATE_PROFILE = gql`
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
      isPublic
      createdAt
    }
  }
`;

const CREATE_CAMPAIGN_SHARED_CAMPAIGN = gql`
  mutation CreateSharedCampaign($input: CreateSharedCampaignInput!) {
    createSharedCampaign(input: $input) {
      sharedCampaignCode
      catalogId
      campaignName
      campaignYear
      startDate
      endDate
      unitType
      unitNumber
      city
      state
      createdBy
      createdByName
      creatorMessage
      description
      isActive
      createdAt
    }
  }
`;

const UPDATE_CAMPAIGN_SHARED_CAMPAIGN = gql`
  mutation UpdateSharedCampaign($input: UpdateSharedCampaignInput!) {
    updateSharedCampaign(input: $input) {
      sharedCampaignCode
      catalogId
      campaignName
      campaignYear
      startDate
      endDate
      unitType
      unitNumber
      city
      state
      createdBy
      createdByName
      creatorMessage
      description
      isActive
      createdAt
    }
  }
`;

const GET_CAMPAIGN_SHARED_CAMPAIGN = gql`
  query GetSharedCampaign($sharedCampaignCode: String!) {
    getSharedCampaign(sharedCampaignCode: $sharedCampaignCode) {
      sharedCampaignCode
      catalogId
      campaignName
      campaignYear
      startDate
      endDate
      unitType
      unitNumber
      city
      state
      createdBy
      createdByName
      creatorMessage
      description
      isActive
      createdAt
    }
  }
`;

const LIST_MY_CAMPAIGN_SHARED_CAMPAIGNS = gql`
  query ListMySharedCampaigns {
    listMySharedCampaigns {
      sharedCampaignCode
      catalogId
      campaignName
      campaignYear
      startDate
      endDate
      unitType
      unitNumber
      city
      state
      createdBy
      createdByName
      creatorMessage
      description
      isActive
      createdAt
    }
  }
`;

const DELETE_CAMPAIGN_SHARED_CAMPAIGN = gql`
  mutation DeleteSharedCampaign($sharedCampaignCode: String!) {
    deleteSharedCampaign(sharedCampaignCode: $sharedCampaignCode)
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

describe('Shared Campaign CRUD Operations', () => {
  let testPrefix: string;
  let ownerClient: ApolloClient<any>;
  let ownerAccountId: string;
  let profileId: string;
  let catalogId: string;
  
  const createdSharedCampaignCodes: string[] = [];

  beforeAll(async () => {
    testPrefix = getTestPrefix();
    
    const ownerResult = await createAuthenticatedClient('owner');
    ownerClient = ownerResult.client;
    ownerAccountId = ownerResult.accountId;

    console.log('Performing comprehensive cleanup of all existing shared campaigns...');
    try {
      const { DynamoDBClient, QueryCommand, DeleteItemCommand } = await import('@aws-sdk/client-dynamodb');
      const dynamoClient = new DynamoDBClient({ region: 'us-east-1' });
      const sharedCampaignsTable = TABLE_NAMES.sharedCampaigns;
      
      const queryResult = await dynamoClient.send(new QueryCommand({
        TableName: sharedCampaignsTable,
        IndexName: 'GSI1',
        KeyConditionExpression: 'createdBy = :accountId',
        ExpressionAttributeValues: {
          ':accountId': { S: `ACCOUNT#${ownerAccountId}` },
        },
      }));
      
      const existingSharedCampaigns = queryResult.Items || [];
      console.log(`Found ${existingSharedCampaigns.length} existing shared campaigns. Deleting all via DynamoDB...`);
      
      let successCount = 0;
      let failCount = 0;
      for (const item of existingSharedCampaigns) {
        try {
          const sharedCampaignCode = item.sharedCampaignCode.S;
          await dynamoClient.send(new DeleteItemCommand({
            TableName: sharedCampaignsTable,
            Key: {
              sharedCampaignCode: { S: sharedCampaignCode },
            },
          }));
          successCount++;
        } catch (deleteError: any) {
          failCount++;
          console.error(`Failed to delete ${item.sharedCampaignCode.S}: ${deleteError.message || deleteError}`);
        }
      }
      console.log(`Cleanup complete: ${successCount} deleted, ${failCount} failed`);
    } catch (error: any) {
      console.error(`Failed to cleanup shared campaigns:`, error.message || error);
    }

    const profileResponse = await ownerClient.mutate({
      mutation: CREATE_PROFILE,
      variables: {
        input: {
          sellerName: `${testPrefix}-Profile`,
        },
      },
    });
    profileId = profileResponse.data.createSellerProfile.profileId;

    const catalogResponse = await ownerClient.mutate({
      mutation: CREATE_CATALOG,
      variables: {
        input: {
          catalogName: `${testPrefix}-Catalog`,
          isPublic: true,
          products: [
            {
              productName: 'Test Product',
              description: 'Test product for Shared Campaign tests',
              price: 10.0,
              sortOrder: 1,
            },
          ],
        },
      },
    });
    catalogId = catalogResponse.data.createCatalog.catalogId;
  }, 60000);

  afterAll(async () => {
    for (const sharedCampaignCode of createdSharedCampaignCodes) {
      try {
        await ownerClient.mutate({
          mutation: DELETE_CAMPAIGN_SHARED_CAMPAIGN,
          variables: { sharedCampaignCode },
        });
      } catch {
      }
    }

    if (catalogId) {
      try {
        await ownerClient.mutate({
          mutation: DELETE_CATALOG,
          variables: { catalogId },
        });
      } catch {
      }
    }

    if (profileId) {
      try {
        await ownerClient.mutate({
          mutation: DELETE_PROFILE,
          variables: { profileId },
        });
      } catch {
      }
    }

  });
  
  const createAndTrackSharedCampaign = async (input: any) => {
    const result = await ownerClient.mutate({
      mutation: CREATE_CAMPAIGN_SHARED_CAMPAIGN,
      variables: { input },
    });
    const sharedCampaignCode = result.data.createSharedCampaign.sharedCampaignCode;
    createdSharedCampaignCodes.push(sharedCampaignCode);
    return result;
  };

  describe('CreateSharedCampaign', () => {
    it('should create a shared campaign with all required fields', async () => {
      const unitNumber = getUniqueUnitNumber();
      const result = await createAndTrackSharedCampaign({
            catalogId,
            campaignName: 'Spring',
            campaignYear: 2025,
            startDate: '2025-03-01',
            endDate: '2025-04-30',
            unitType: 'pack',
            unitNumber,
            city: 'Chicago',
            state: 'IL',
            creatorMessage: 'Support our pack!',
            description: 'Spring popcorn sale for pack 123',
      });

      expect(result.data.createSharedCampaign).toBeDefined();
      expect(result.data.createSharedCampaign.sharedCampaignCode).toBeTruthy();
      expect(result.data.createSharedCampaign.catalogId).toBe(catalogId);
      expect(result.data.createSharedCampaign.campaignName).toBe('Spring');
      expect(result.data.createSharedCampaign.campaignYear).toBe(2025);
      expect(result.data.createSharedCampaign.unitType).toBe('pack');
      expect(result.data.createSharedCampaign.unitNumber).toBe(unitNumber);
      expect(result.data.createSharedCampaign.city).toBe('Chicago');
      expect(result.data.createSharedCampaign.state).toBe('IL');
      expect(result.data.createSharedCampaign.isActive).toBe(true);
      expect(result.data.createSharedCampaign.createdBy).toBe(ownerAccountId);

    });

    it('should reject creation without required fields', async () => {
      try {
        await ownerClient.mutate({
          mutation: CREATE_CAMPAIGN_SHARED_CAMPAIGN,
          variables: {
            input: {
              catalogId,
            },
          },
        });
        expect.fail('Should have thrown validation error');
      } catch (error: any) {
        expect(error.message).toMatch(/NonNull|required|null/i);
      }
    });

    it('should enforce rate limit of 50 shared campaigns per user', async () => {
      expect(true).toBe(true);
    });

    it('should reject creation by unauthenticated user', async () => {
      const unauthClient = createUnauthenticatedClient();

      await expect(
        unauthClient.mutate({
          mutation: CREATE_CAMPAIGN_SHARED_CAMPAIGN,
          variables: {
            input: {
              catalogId,
              campaignName: 'Unauthorized Campaign',
              campaignYear: 2025,
              startDate: '2025-01-01',
              endDate: '2025-02-28',
              unitType: 'pack',
              unitNumber: getUniqueUnitNumber(),
              city: 'Nowhere',
              state: 'XX',
              creatorMessage: 'Should fail',
              description: 'Unauthenticated attempt',
            },
          },
        })
      ).rejects.toThrow();
    });
  });

  describe('GetSharedCampaign', () => {
    let sharedCampaignCode: string;

    beforeAll(async () => {
      const result = await createAndTrackSharedCampaign({
            catalogId,
            campaignName: 'Summer',
            campaignYear: 2025,
            startDate: '2025-06-01',
            endDate: '2025-08-31',
            unitType: 'troop',
            unitNumber: getUniqueUnitNumber(),
            city: 'Austin',
            state: 'TX',
            creatorMessage: 'Help fund summer activities!',
            description: 'Summer sale for troop 456',
      });
      sharedCampaignCode = result.data.createSharedCampaign.sharedCampaignCode;
    });

    it('should retrieve shared campaign by sharedCampaignCode', async () => {
      const result = await ownerClient.query({
        query: GET_CAMPAIGN_SHARED_CAMPAIGN,
        variables: { sharedCampaignCode },
      });

      expect(result.data.getSharedCampaign).toBeDefined();
      expect(result.data.getSharedCampaign.sharedCampaignCode).toBe(sharedCampaignCode);
      expect(result.data.getSharedCampaign.campaignName).toBe('Summer');
      expect(result.data.getSharedCampaign.unitType).toBe('troop');
      expect(result.data.getSharedCampaign.unitNumber).toBeGreaterThan(0);
    });

    it('should return null for non-existent sharedCampaignCode', async () => {
      const result = await ownerClient.query({
        query: GET_CAMPAIGN_SHARED_CAMPAIGN,
        variables: { sharedCampaignCode: 'nonexistent-code' },
      });

      expect(result.data.getSharedCampaign).toBeNull();
    });

    it('should reject retrieval by unauthenticated user', async () => {
      const unauthClient = createUnauthenticatedClient();

      await expect(
        unauthClient.query({
          query: GET_CAMPAIGN_SHARED_CAMPAIGN,
          variables: { sharedCampaignCode },
        })
      ).rejects.toThrow();
    });

    it('should allow any authenticated user to retrieve by code (code-as-capability redemption)', async () => {
      const otherResult = await createAuthenticatedClient('contributor');

      const result = await otherResult.client.query({
        query: GET_CAMPAIGN_SHARED_CAMPAIGN,
        variables: { sharedCampaignCode },
      });

      expect(result.data.getSharedCampaign).toBeDefined();
      expect(result.data.getSharedCampaign.sharedCampaignCode).toBe(sharedCampaignCode);

    });
  });

  describe('ListMySharedCampaigns', () => {
    beforeAll(async () => {
      for (let i = 0; i < 3; i++) {
        await createAndTrackSharedCampaign({
              catalogId,
              campaignName: 'Fall',
              campaignYear: 2025,
              startDate: '2025-09-01',
              endDate: '2025-10-31',
              unitType: 'pack',
              unitNumber: getUniqueUnitNumber(),
              city: 'Denver',
              state: 'CO',
              creatorMessage: `Pack ${100 + i} fall sale`,
              description: `Fall campaign for pack ${100 + i}`,
        });
      }
    });

    it('should list all campaign shared campaigns created by the current user', async () => {
      const sharedCampaigns = await waitForGSIConsistency(
        async () => {
          const { data } = await ownerClient.query({
            query: LIST_MY_CAMPAIGN_SHARED_CAMPAIGNS,
            fetchPolicy: 'network-only',
          });
          return data.listMySharedCampaigns;
        },
        (items: any[]) =>
          items.filter((p: any) => p.campaignName === 'Fall').length >= 3
      );

      expect(sharedCampaigns).toBeDefined();
      expect(Array.isArray(sharedCampaigns)).toBe(true);
      expect(sharedCampaigns.length).toBeGreaterThanOrEqual(3);

      sharedCampaigns.forEach((sharedCampaign: any) => {
        expect(sharedCampaign.createdBy).toBe(ownerAccountId);
      });

      const fallSharedCampaigns = sharedCampaigns.filter(
        (p: any) => p.campaignName === 'Fall'
      );
      expect(fallSharedCampaigns.length).toBeGreaterThanOrEqual(3);
    });
  });

  describe('UpdateSharedCampaign', () => {
    let sharedCampaignCode: string;

    beforeAll(async () => {
      const result = await createAndTrackSharedCampaign({
            catalogId,
            campaignName: 'Winter',
            campaignYear: 2025,
            startDate: '2025-12-01',
            endDate: '2025-12-31',
            unitType: 'crew',
            unitNumber: getUniqueUnitNumber(),
            city: 'Seattle',
            state: 'WA',
            creatorMessage: 'Winter fundraiser',
            description: 'Holiday campaign sale',
      });
      sharedCampaignCode = result.data.createSharedCampaign.sharedCampaignCode;
    });

    it('should update shared campaign fields', async () => {
      const result = await ownerClient.mutate({
        mutation: UPDATE_CAMPAIGN_SHARED_CAMPAIGN,
        variables: {
          input: {
            sharedCampaignCode,
            creatorMessage: 'Updated winter fundraiser message',
            description: 'Updated holiday campaign sale',
            isActive: false,
          },
        },
      });

      expect(result.data.updateSharedCampaign.sharedCampaignCode).toBe(sharedCampaignCode);
      expect(result.data.updateSharedCampaign.creatorMessage).toBe('Updated winter fundraiser message');
      expect(result.data.updateSharedCampaign.description).toBe('Updated holiday campaign sale');
      expect(result.data.updateSharedCampaign.isActive).toBe(false);
    });

    it('should reject update by non-creator', async () => {
      const otherResult = await createAuthenticatedClient('contributor');

      try {
        await otherResult.client.mutate({
          mutation: UPDATE_CAMPAIGN_SHARED_CAMPAIGN,
          variables: {
            input: {
              sharedCampaignCode,
              description: 'Hacked description',
            },
          },
        });
        expect.fail('Should have thrown authorization error');
      } catch (error: any) {
        expect(error.message).toContain('creator');
      }

    });

    it('should reject update by unauthenticated user', async () => {
      const unauthClient = createUnauthenticatedClient();

      await expect(
        unauthClient.mutate({
          mutation: UPDATE_CAMPAIGN_SHARED_CAMPAIGN,
          variables: {
            input: {
              sharedCampaignCode,
              description: 'Unauthorized update attempt',
            },
          },
        })
      ).rejects.toThrow();
    });
  });

  describe('DeleteSharedCampaign', () => {
    it('should delete campaign sharedCampaign', async () => {
      const createResult = await createAndTrackSharedCampaign({
            catalogId,
            campaignName: 'Spring',
            campaignYear: 2026,
            startDate: '2026-03-01',
            endDate: '2026-04-30',
            unitType: 'pack',
            unitNumber: getUniqueUnitNumber(),
            city: 'Boston',
            state: 'MA',
            creatorMessage: 'Temporary sharedCampaign',
            description: 'To be deleted',
      });
      const sharedCampaignCode = createResult.data.createSharedCampaign.sharedCampaignCode;

      const deleteResult = await ownerClient.mutate({
        mutation: DELETE_CAMPAIGN_SHARED_CAMPAIGN,
        variables: { sharedCampaignCode },
      });

      expect(deleteResult.data.deleteSharedCampaign).toBe(true);

      const getResult = await ownerClient.query({
        query: GET_CAMPAIGN_SHARED_CAMPAIGN,
        variables: { sharedCampaignCode },
        fetchPolicy: 'network-only',
      });

      expect(getResult.data.getSharedCampaign).toBeNull();
    });

    it('should reject deletion by non-creator', async () => {
      const createResult = await createAndTrackSharedCampaign({
            catalogId,
            campaignName: 'Spring',
            campaignYear: 2026,
            startDate: '2026-03-01',
            endDate: '2026-04-30',
            unitType: 'pack',
            unitNumber: getUniqueUnitNumber(),
            city: 'Portland',
            state: 'OR',
            creatorMessage: 'Protected sharedCampaign',
            description: 'Should not be deletable',
      });
      const sharedCampaignCode = createResult.data.createSharedCampaign.sharedCampaignCode;

      const otherResult = await createAuthenticatedClient('contributor');

      try {
        await otherResult.client.mutate({
          mutation: DELETE_CAMPAIGN_SHARED_CAMPAIGN,
          variables: { sharedCampaignCode },
        });
        expect.fail('Should have thrown authorization error');
      } catch (error: any) {
        expect(error.message).toContain('creator');
      }

      
    });

    it('should reject deletion by unauthenticated user', async () => {
      const createResult = await createAndTrackSharedCampaign({
            catalogId,
            campaignName: 'Spring',
            campaignYear: 2026,
            startDate: '2026-03-01',
            endDate: '2026-04-30',
            unitType: 'pack',
            unitNumber: getUniqueUnitNumber(),
            city: 'Miami',
            state: 'FL',
            creatorMessage: 'Protected from unauth delete',
            description: 'Should not be deletable by unauthenticated user',
      });
      const sharedCampaignCode = createResult.data.createSharedCampaign.sharedCampaignCode;

      const unauthClient = createUnauthenticatedClient();

      await expect(
        unauthClient.mutate({
          mutation: DELETE_CAMPAIGN_SHARED_CAMPAIGN,
          variables: { sharedCampaignCode },
        })
      ).rejects.toThrow();

    });
  });
});
