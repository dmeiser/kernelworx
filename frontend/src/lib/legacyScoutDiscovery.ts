/**
 * Legacy Scout discovery (delivery checklist §8.1.1,
 * BROWSER_REPORTING_ARCHITECTURE §8 Phase 2).
 *
 * The legacy unit report starts from people, not campaigns: `getUnitReport` asks
 * which SellerProfiles the caller may read, then reads those profiles' campaigns
 * and orders. The browser replacement has to start at the same place and answer
 * the same question with the same two reads the application already has —
 * `listMyProfiles` for the profiles the caller owns, `listMyShares` for the
 * profiles shared to them — because those resolvers are where the owner check and
 * the share check live. Discovery in the browser cannot widen that: a profile the
 * server did not hand back simply is not in the report, which is how a revoked
 * share disappears immediately and how a cross-tenant caller gets nothing.
 *
 * The two reads overlap. An owner is shared with herself by some historical
 * share rows, and one profile can be reachable as both an owned profile and a
 * share, so the pair is deduplicated by the profile's stable ID (`profileId`, the
 * `PROFILE#`-prefixed key) rather than by name or by unit: two scouts in one unit
 * with the same display name are two rows, and one profile reached twice is one
 * scout. A duplicate is not a fault to report — it is a row to fold — and the
 * fold counts what it folded so a caller can see how much of the discovery was
 * overlap.
 *
 * The unit and catalog metadata the report groups by is *not* read here.
 * `listMyProfiles` answers no unit fields at all, and a share carries only what
 * the sharer saw when the share was written. The authoritative unit identity and
 * catalog key of a row are the campaign's own (`unitType`, `unitNumber`, `city`,
 * `state`, `catalogId`), which `legacyReportLoader` reads and matches. What this
 * module keeps from the discovery reads is the display name and the READ/WRITE
 * semantics, both of which the caller's access — not the record — decides.
 */

import type { ApolloClient } from '@apollo/client';
import { LIST_MY_PROFILES, LIST_MY_SHARES } from './graphql';
import { legacyConnectionFetcher } from './legacyConnection';
import { hasValue } from './legacyReportLoader';
import { abortContext, loadReportDataset, type ReportPageFetcher, type ReportProgress } from './reportLoader';

/** What a caller may do with a profile; WRITE implies READ, as the server's share check reads it. */
export type LegacyPermission = 'READ' | 'WRITE';

/** One profile the caller was told about, before the two reads are folded together. */
export interface LegacyScoutRecord {
  profileId: string;
  ownerAccountId: string;
  /** As the record holds it: a profile written without a name answers none. */
  sellerName: string | null;
  unitType?: string | null;
  unitNumber?: number | null;
  isOwner: boolean;
  permissions?: readonly LegacyPermission[] | null;
}

/** A scout in the report: one profile, folded, with the access the caller holds on it. */
export interface LegacyScout {
  profileId: string;
  ownerAccountId: string;
  /** The name as read; `legacyUnitSummary` is where an absent name defaults, as the endpoint does. */
  sellerName: string | null;
  /** The unit the share row saw for this profile, when one carried it; the campaign is the grouping key. */
  unitType: string | null;
  unitNumber: number | null;
  isOwner: boolean;
  permissions: LegacyPermission[];
  /** Whether this profile may contribute rows at all — the browser half of the server's READ check. */
  canRead: boolean;
}

/** The discovery, with what the two reads actually answered. */
export interface LegacyScoutDataset {
  scouts: LegacyScout[];
  /** Counts, so a report can name the sources it assembled from rather than a bare scout list. */
  source: {
    profileRows: number;
    shareRows: number;
    /** Rows the dedup folded away: the same profile reached by both reads, or shared twice. */
    duplicateRows: number;
    /** Scouts dropped for holding no READ (and no WRITE, which is a READ). */
    unreadable: number;
  };
}

/** The two discovery reads, in the shape the folding code needs and a test can script. */
export interface LegacyDiscoveryReads {
  profilePage: ReportPageFetcher<LegacyScoutRecord>;
  shareRows: () => Promise<readonly LegacyScoutRecord[]>;
  /**
   * The cancellation the reads were built with, when they were built with one.
   *
   * It travels with the reads so a caller wires a cancellation once. A signal
   * handed only to the reads would cancel the HTTP request while the walk treats
   * the resulting AbortError as a transient failure — retrying it and reporting a
   * failed page for what the caller cancelled.
   */
  signal?: AbortSignal;
}

/** WRITE grants READ, which is exactly how `utils/auth._has_required_permission` reads a share. */
function grantsRead(permissions: readonly LegacyPermission[]): boolean {
  return permissions.includes('READ') || permissions.includes('WRITE');
}

/** The permissions one discovery row grants: an owner holds both, a share grants what it says. */
function permissionsOf(record: LegacyScoutRecord): LegacyPermission[] {
  if (record.isOwner) return ['READ', 'WRITE'];
  return [...(record.permissions ?? [])];
}

/** The fold of one profile: ownership wins, and so does whichever side names the unit. */
function foldScout(records: readonly LegacyScoutRecord[]): LegacyScout {
  const first = records[0];
  const permissions: LegacyPermission[] = [];
  for (const record of records) {
    for (const permission of permissionsOf(record)) {
      if (!permissions.includes(permission)) permissions.push(permission);
    }
  }
  return {
    profileId: first.profileId,
    ownerAccountId: first.ownerAccountId,
    sellerName: namedOf(records),
    unitType: unitValueOf(records, 'unitType'),
    unitNumber: unitValueOf(records, 'unitNumber'),
    isOwner: records.some((record) => record.isOwner),
    permissions,
    canRead: records.some((record) => grantsRead(permissionsOf(record))),
  };
}

/** The name the fold keeps: whichever discovery read named one, the owner's read first. */
function namedOf(records: readonly LegacyScoutRecord[]): string | null {
  for (const record of records) {
    // A name of `''` is a name — the endpoint keeps it — while an absent attribute
    // is not, and a GraphQL answer may leave it null or omit it entirely.
    if (typeof record.sellerName === 'string') return record.sellerName;
  }
  return null;
}

/** The unit metadata the fold keeps: whichever read named it, the owner's read first. */
function unitValueOf(records: readonly LegacyScoutRecord[], field: 'unitType'): string | null;
function unitValueOf(records: readonly LegacyScoutRecord[], field: 'unitNumber'): number | null;
function unitValueOf(
  records: readonly LegacyScoutRecord[],
  field: 'unitType' | 'unitNumber',
): string | number | null {
  for (const record of records) {
    const value = unitFieldOf(record, field);
    if (hasValue(value)) return value;
  }
  return null;
}

/** The unit field one discovery row names, with an absent value read as null. */
function unitFieldOf(
  record: LegacyScoutRecord,
  field: 'unitType' | 'unitNumber',
): string | number | null {
  return field === 'unitType' ? (record.unitType ?? null) : (record.unitNumber ?? null);
}

/**
 * Fold the two discovery reads into one scout per profile ID.
 *
 * Order is the order the reads answered, with owned profiles first, because the
 * report's seller rows are assembled in scout order and an unstable order makes
 * two runs of the same report look like different reports.
 */
export function foldLegacyScouts(
  profileRows: readonly LegacyScoutRecord[],
  shareRows: readonly LegacyScoutRecord[],
): LegacyScoutDataset {
  const byProfileId = new Map<string, LegacyScoutRecord[]>();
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

/** Discovery's cancellation and page size, passed straight to the shared walker. */
export interface LegacyDiscoveryOptions {
  limit?: number;
  signal?: AbortSignal;
  onProgress?: (progress: ReportProgress) => void;
}

/**
 * The one cancellation a discovery load obeys.
 *
 * Two halves listen: the walk's abort checks, and the HTTP requests the reads were
 * built with. Handed two different signals, the walk follows one and the socket the
 * other, and the half nobody is watching cancels as a plain AbortError — which
 * carries no GraphQL code, so the walker retries it and reports a failed page for a
 * load someone cancelled. There is no way to serve two cancellations at once, so
 * the mismatch is named where it is made.
 *
 * One signal handed to both halves, or to either alone, is ordinary discovery.
 */
function discoverySignal(options: LegacyDiscoveryOptions, reads: LegacyDiscoveryReads): AbortSignal | undefined {
  if (options.signal !== undefined && reads.signal !== undefined && options.signal !== reads.signal) {
    // A caller mistake, not a load outcome: the load never starts, so there is no
    // page, cursor or row set for a ReportLoadError to carry.
    throw new Error('Discovery was given two cancellations: pass the same signal to the reads and to the walk.');
  }
  return options.signal ?? reads.signal;
}

/**
 * Run the two discovery reads and fold them.
 *
 * Every page of `listMyProfiles` is walked by the shared loader, so a profile on
 * a later page cannot be missing from the report; `listMyShares` is one answer,
 * and a failed share read fails discovery rather than reporting the owned half of
 * the caller's unit.
 */
export async function discoverLegacyScouts(
  reads: LegacyDiscoveryReads,
  options: LegacyDiscoveryOptions = {},
): Promise<LegacyScoutDataset> {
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
  const folded = foldLegacyScouts(profiles.rows, shares);
  return {
    scouts: folded.scouts,
    source: { ...folded.source, profileRows: profiles.rows.length, shareRows: shares.length },
  };
}

/**
 * The discovery reads against the shipped GraphQL documents.
 *
 * Only these two operations are used, and they are the application's existing
 * ones: discovery adds no read of its own, so the caller's view of which scouts
 * exist is exactly the view the resolvers already grant.
 */
export function legacyDiscoveryReads(
  client: ApolloClient,
  options: { signal?: AbortSignal } = {},
): LegacyDiscoveryReads {
  return {
    profilePage: legacyConnectionFetcher<LegacyScoutRecord>({
      client,
      query: LIST_MY_PROFILES,
      rootField: 'listMyProfiles',
      rowsField: 'profiles',
      signal: options.signal,
    }),
    signal: options.signal,
    shareRows: async () => {
      const { data, error } = await client.query<{ listMyShares: readonly LegacyScoutRecord[] }>({
        query: LIST_MY_SHARES,
        fetchPolicy: 'no-cache',
        // Where Apollo's HttpLink reads a cancellation, so a cancel stops the
        // request instead of only stopping the walk after the answer arrives.
        context: abortContext(options.signal),
      });
      if (error) throw error;
      return data?.listMyShares ?? [];
    },
  };
}
