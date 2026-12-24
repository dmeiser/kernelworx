import type { ApolloClient } from '@apollo/client';
import { LIST_MY_PROFILES, LIST_MY_SHARES_SUMMARY } from './graphql';
import { tokenConnectionFetcher } from './tokenConnection';
import { hasValue } from './sharedCampaignReportLoader';
import { abortContext, loadReportDataset, type ReportPageFetcher, type ReportProgress } from './reportLoader';

export type SharedCampaignPermission = 'READ' | 'WRITE';

export interface SharedCampaignScoutRecord {
  profileId: string;
  ownerAccountId: string;
  sellerName: string;
  unitType?: string | null;
  unitNumber?: number | null;
  isOwner: boolean;
  permissions?: readonly SharedCampaignPermission[] | null;
}

export interface SharedCampaignScout {
  profileId: string;
  ownerAccountId: string;
  sellerName: string;
  unitType: string | null;
  unitNumber: number | null;
  isOwner: boolean;
  permissions: SharedCampaignPermission[];
  canRead: boolean;
}

export interface SharedCampaignScoutDataset {
  scouts: SharedCampaignScout[];
  source: {
    profileRows: number;
    shareRows: number;
    duplicateRows: number;
    unreadable: number;
  };
}

export interface SharedCampaignDiscoveryReads {
  profilePage: ReportPageFetcher<SharedCampaignScoutRecord>;
  shareRows: () => Promise<readonly SharedCampaignScoutRecord[]>;
  signal?: AbortSignal;
}

function grantsRead(permissions: readonly SharedCampaignPermission[]): boolean {
  return permissions.includes('READ') || permissions.includes('WRITE');
}

function permissionsOf(record: SharedCampaignScoutRecord): SharedCampaignPermission[] {
  if (record.isOwner) return ['READ', 'WRITE'];
  return [...(record.permissions ?? [])];
}

function foldScout(records: readonly SharedCampaignScoutRecord[]): SharedCampaignScout {
  const first = records[0];
  const permissions: SharedCampaignPermission[] = [];
  for (const record of records) {
    for (const permission of permissionsOf(record)) {
      if (!permissions.includes(permission)) permissions.push(permission);
    }
  }
  return {
    profileId: first.profileId,
    ownerAccountId: first.ownerAccountId,
    sellerName: first.sellerName,
    unitType: unitValueOf(records, 'unitType'),
    unitNumber: unitValueOf(records, 'unitNumber'),
    isOwner: records.some((record) => record.isOwner),
    permissions,
    canRead: records.some((record) => grantsRead(permissionsOf(record))),
  };
}

function unitValueOf(records: readonly SharedCampaignScoutRecord[], field: 'unitType'): string | null;
function unitValueOf(records: readonly SharedCampaignScoutRecord[], field: 'unitNumber'): number | null;
function unitValueOf(records: readonly SharedCampaignScoutRecord[], field: 'unitType' | 'unitNumber'): string | number | null {
  for (const record of records) {
    const value = unitFieldOf(record, field);
    if (hasValue(value)) return value;
  }
  return null;
}

function unitFieldOf(record: SharedCampaignScoutRecord, field: 'unitType' | 'unitNumber'): string | number | null {
  return field === 'unitType' ? (record.unitType ?? null) : (record.unitNumber ?? null);
}

export function foldSharedCampaignScouts(
  profileRows: readonly SharedCampaignScoutRecord[],
  shareRows: readonly SharedCampaignScoutRecord[],
): SharedCampaignScoutDataset {
  const byProfileId = new Map<string, SharedCampaignScoutRecord[]>();
  for (const record of [...profileRows, ...shareRows]) {
    const existing = byProfileId.get(record.profileId);
    if (existing) existing.push(record);
    else byProfileId.set(record.profileId, [record]);
  }
  const all = [...byProfileId.values()].map(foldScout);
  const scouts = all.filter((scout) => scout.canRead);
  return {
    scouts,
    source: {
      profileRows: profileRows.length,
      shareRows: shareRows.length,
      duplicateRows: profileRows.length + shareRows.length - all.length,
      unreadable: all.length - scouts.length,
    },
  };
}

export interface SharedCampaignDiscoveryOptions {
  limit?: number;
  signal?: AbortSignal;
  onProgress?: (progress: ReportProgress) => void;
}

function discoverySignal(options: SharedCampaignDiscoveryOptions, reads: SharedCampaignDiscoveryReads): AbortSignal | undefined {
  if (options.signal !== undefined && reads.signal !== undefined && options.signal !== reads.signal) {
    throw new Error('Discovery was given two cancellations: pass the same signal to the reads and to the walk.');
  }
  return options.signal ?? reads.signal;
}

export async function discoverSharedCampaignScouts(
  reads: SharedCampaignDiscoveryReads,
  options: SharedCampaignDiscoveryOptions = {},
): Promise<SharedCampaignScoutDataset> {
  const signal = discoverySignal(options, reads);
  const profiles = await loadReportDataset(reads.profilePage, {
    limit: options.limit,
    signal,
    onProgress: options.onProgress,
    identity: (row) => row.profileId,
  });
  signal?.throwIfAborted();
  const shares = await reads.shareRows();
  signal?.throwIfAborted();
  const folded = foldSharedCampaignScouts(profiles.rows, shares);
  return {
    scouts: folded.scouts,
    source: { ...folded.source, profileRows: profiles.rows.length, shareRows: shares.length },
  };
}

export function sharedCampaignDiscoveryReads(
  client: ApolloClient,
  options: { signal?: AbortSignal } = {},
): SharedCampaignDiscoveryReads {
  return {
    profilePage: tokenConnectionFetcher<SharedCampaignScoutRecord>({
      client,
      query: LIST_MY_PROFILES,
      rootField: 'listMyProfiles',
      rowsField: 'profiles',
      signal: options.signal,
    }),
    signal: options.signal,
    shareRows: async () => {
      const { data, error } = await client.query<{ listMyShares: readonly SharedCampaignScoutRecord[] }>({
        query: LIST_MY_SHARES_SUMMARY,
        fetchPolicy: 'no-cache',
        context: abortContext(options.signal),
      });
      if (error) throw error;
      return data?.listMyShares ?? [];
    },
  };
}
