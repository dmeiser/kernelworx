
import { ApolloClient, gql } from '@apollo/client';
import { cleanupTestData } from './testData';

interface TrackedResource {
  type: 'profile' | 'campaign' | 'order' | 'catalog' | 'share' | 'invite';
  id: string;
  parentId?: string;
  client?: ApolloClient;
  targetAccountId?: string;
}

const resourceRegistry: Map<string, TrackedResource[]> = new Map();

function getResourceList(suiteId: string): TrackedResource[] {
  if (!resourceRegistry.has(suiteId)) {
    resourceRegistry.set(suiteId, []);
  }
  return resourceRegistry.get(suiteId)!;
}

export function trackResource(
  suiteId: string,
  type: TrackedResource['type'],
  id: string,
  parentId?: string,
  client?: ApolloClient,
  targetAccountId?: string
): void {
  const resources = getResourceList(suiteId);
  resources.push({ type, id, parentId, client, targetAccountId });
  const details = type === 'share' && targetAccountId 
    ? ` (targetAccount: ${targetAccountId})` 
    : parentId ? ` (parent: ${parentId})` : '';
  console.log(`📝 Tracked ${type}: ${id}${details}`);
}

export async function cleanupAllTrackedResources(suiteId: string): Promise<void> {
  const resources = getResourceList(suiteId);
  
  if (resources.length === 0) {
    console.log('✅ No tracked resources to clean up');
    return;
  }

  console.log(`🧹 Cleaning up ${resources.length} tracked resources...`);

  const profiles = new Set<string>();
  const catalogs = new Set<string>();
  const childResources: TrackedResource[] = [];

  for (const resource of resources) {
    if (resource.type === 'profile') {
      profiles.add(resource.id);
    } else if (resource.type === 'catalog') {
      catalogs.add(resource.id);
    } else {
      childResources.push(resource);
    }
  }

  for (let i = childResources.length - 1; i >= 0; i--) {
    const resource = childResources[i];
    try {
      await deleteResource(resource);
      console.log(`✅ Deleted ${resource.type}: ${resource.id}`);
    } catch (error) {
      console.warn(`⚠️  Failed to delete ${resource.type} ${resource.id}:`, error);
    }
  }

  for (const catalogId of catalogs) {
    try {
      await deleteCatalog(catalogId, suiteId);
      console.log(`✅ Deleted catalog: ${catalogId}`);
    } catch (error) {
      console.warn(`⚠️  Failed to delete catalog ${catalogId}:`, error);
    }
  }

  for (const profileId of profiles) {
    try {
      await deleteProfile(profileId, suiteId);
      console.log(`✅ Deleted profile: ${profileId}`);
    } catch (error) {
      console.warn(`⚠️  Failed to delete profile ${profileId}:`, error);
    }
  }

  resourceRegistry.delete(suiteId);
  console.log('✅ All tracked resources cleaned up');
}

async function deleteResource(resource: TrackedResource): Promise<void> {
  if (!resource.client) {
    throw new Error(`No client available to delete ${resource.type} ${resource.id}`);
  }

  const client = resource.client;

  switch (resource.type) {
    case 'order':
      await client.mutate({
        mutation: DELETE_ORDER,
        variables: { orderId: resource.id },
      });
      break;

    case 'campaign':
      await client.mutate({
        mutation: DELETE_CAMPAIGN,
        variables: { campaignId: resource.id },
      });
      break;

    case 'share':
      if (!resource.parentId) {
        throw new Error('Share requires parentId (profileId)');
      }
      if (!resource.targetAccountId) {
        throw new Error('Share requires targetAccountId for deletion');
      }
      await client.mutate({
        mutation: REVOKE_SHARE,
        variables: {
          input: {
            profileId: resource.parentId,
            targetAccountId: resource.targetAccountId,
          },
        },
      });
      break;

    case 'invite':
      console.log(`⏭️  Skipping invite deletion (auto-expires): ${resource.id}`);
      break;

    case 'catalog':
      await client.mutate({
        mutation: DELETE_CATALOG,
        variables: { catalogId: resource.id },
      });
      break;

    case 'profile':
      await client.mutate({
        mutation: DELETE_PROFILE,
        variables: { profileId: resource.id },
      });
      break;

    default:
      console.warn(`⚠️  Unknown resource type: ${resource.type}`);
  }
}

async function deleteProfile(profileId: string, suiteId: string): Promise<void> {
  const resources = getResourceList(suiteId);
  const profileResource = resources.find(r => r.type === 'profile' && r.id === profileId);
  
  if (!profileResource?.client) {
    console.warn(`⚠️  No client found for profile ${profileId}, skipping`);
    return;
  }

  await deleteResource(profileResource);
}

async function deleteCatalog(catalogId: string, suiteId: string): Promise<void> {
  const resources = getResourceList(suiteId);
  const catalogResource = resources.find(r => r.type === 'catalog' && r.id === catalogId);
  
  if (!catalogResource?.client) {
    console.warn(`⚠️  No client found for catalog ${catalogId}, skipping`);
    return;
  }

  await deleteResource(catalogResource);
}

const DELETE_PROFILE = gql`
  mutation DeleteSellerProfile($profileId: ID!) {
    deleteSellerProfile(profileId: $profileId)
  }
`;

const DELETE_CAMPAIGN = gql`
  mutation DeleteCampaign($campaignId: ID!) {
    deleteCampaign(campaignId: $campaignId)
  }
`;

const DELETE_ORDER = gql`
  mutation DeleteOrder($orderId: ID!) {
    deleteOrder(orderId: $orderId)
  }
`;

const DELETE_CATALOG = gql`
  mutation DeleteCatalog($catalogId: ID!) {
    deleteCatalog(catalogId: $catalogId)
  }
`;

const REVOKE_SHARE = gql`
  mutation RevokeShare($input: RevokeShareInput!) {
    revokeShare(input: $input)
  }
`;

export function getTrackedResourceCount(suiteId: string): number {
  return getResourceList(suiteId).length;
}
