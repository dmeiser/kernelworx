/**
 * unitCampaignJoin lib tests
 *
 * Pure-helper coverage for the shared join workflow logic: profile
 * joinability, lookup-outcome mapping, join-eligibility gates, catalog
 * matching, the create-seller-campaign dialog defaults, and the canonical
 * invite URL (the QR payload). Every branch here mirrors a UI decision made
 * by `UnitCampaignJoinFlow` (and its two hosts, `/join` and Accept Invite's
 * Unit Campaign mode), and every gate is re-validated server-side before a
 * join is accepted.
 */

// cspell:ignore joinability

import { describe, test, expect } from 'vitest';
import { CombinedGraphQLErrors } from '@apollo/client/errors';
import type { GqlListCampaignsByProfileQuery } from '../../src/types/graphql-generated';
import {
  buildJoinInviteUrl,
  buildJoinSuccessMessage,
  canJoinWithProfile,
  defaultCreateCampaignName,
  defaultCreateCampaignYear,
  describeCampaignLine,
  describeCampaignOption,
  describeProfileOption,
  describeStatusLine,
  describeUnitLine,
  extractCampaigns,
  getErrorMessage,
  hasActiveCampaign,
  hasNoMatchingCampaigns,
  isCampaignCatalogMatch,
  isCodeEmpty,
  isJoinDisabled,
  isJoinSelectionReady,
  isLookupDisabled,
  isSelectionReady,
  mergeProfiles,
  needsCampaignCreation,
  noMatchingCatalogMessage,
  normalizeCatalogId,
  resolveLookupOutcome,
  selectedCampaignMatchesCatalog,
  shouldOfferCampaignCreation,
  trimCode,
  validateCreateCampaignForm,
  type JoinInfo,
} from '../../src/lib/unitCampaignJoin';

const TIMESTAMP = '2026-01-01T00:00:00Z';

const baseJoinInfo: JoinInfo = {
  __typename: 'UnitCampaignJoinInfo',
  unitCampaignId: 'UNITCAMPAIGN#uc1',
  unitId: 'UNIT#u1',
  unitDisplayName: 'Springfield Pack',
  unitType: 'Pack',
  unitNumber: 124,
  city: 'Springfield',
  state: 'IL',
  campaignName: 'Fall 2026',
  campaignYear: 2026,
  catalogId: 'CATALOG#cat1',
  catalogName: "2026 Trail's End",
  isActive: true,
};

const ownedProfile = {
  profileId: 'PROFILE#p1',
  sellerName: 'Scout Alpha',
  isOwner: true,
  permissions: [],
};

const writeSharedProfile = {
  profileId: 'PROFILE#p2',
  sellerName: 'Scout Beta',
  isOwner: false,
  permissions: ['WRITE'],
};

const readOnlyProfile = {
  profileId: 'PROFILE#p3',
  sellerName: 'Read Only Scout',
  isOwner: false,
  permissions: ['READ'],
};

const profileCampaign = {
  __typename: 'Campaign' as const,
  campaignId: 'CAMPAIGN#c1',
  profileId: 'PROFILE#p1',
  campaignName: 'Fall Fundraiser',
  campaignYear: 2026,
  isActive: true,
  catalogId: 'CATALOG#cat1',
  createdAt: TIMESTAMP,
  updatedAt: TIMESTAMP,
};

describe('unitCampaignJoin code and error helpers', () => {
  test('trimCode trims whitespace and isCodeEmpty sees through it', () => {
    expect(trimCode('  JOIN123  ')).toBe('JOIN123');
    expect(isCodeEmpty('   ')).toBe(true);
    expect(isCodeEmpty('JOIN123')).toBe(false);
  });

  test('getErrorMessage prefers the message, falls back for empty messages and non-Errors', () => {
    expect(getErrorMessage(new Error('boom'), 'fallback')).toBe('boom');
    expect(getErrorMessage(new Error(''), 'fallback')).toBe('fallback');
    expect(getErrorMessage('not-an-error', 'fallback')).toBe('fallback');
  });
});

describe('unitCampaignJoin profile joinability', () => {
  test('canJoinWithProfile keeps owners and WRITE shares, drops read-only', () => {
    expect(canJoinWithProfile(ownedProfile)).toBe(true);
    expect(canJoinWithProfile(writeSharedProfile)).toBe(true);
    expect(canJoinWithProfile(readOnlyProfile)).toBe(false);
    expect(canJoinWithProfile({ ...readOnlyProfile, permissions: undefined })).toBe(false);
  });

  test('accessibleProfiles filters out read-only shares', () => {
    const accessible = [ownedProfile, writeSharedProfile, readOnlyProfile].filter(canJoinWithProfile);
    expect(accessible.map((p) => p.sellerName)).toEqual(['Scout Alpha', 'Scout Beta']);
  });

  test('mergeProfiles combines owned and shared profiles and gives owned precedence', () => {
    const merged = mergeProfiles(
      [
        {
          profileId: 'PROFILE#p1',
          sellerName: 'Scout Alpha',
          ownerAccountId: 'acct-1',
          createdAt: TIMESTAMP,
          updatedAt: TIMESTAMP,
          isOwner: true,
          permissions: [],
          latestCampaign: null,
          __typename: 'SellerProfile' as const,
        },
      ],
      [
        {
          __typename: 'SharedProfile',
          profileId: 'PROFILE#p1',
          ownerAccountId: 'other',
          sellerName: 'Duplicate Shared Name',
          createdAt: TIMESTAMP,
          updatedAt: TIMESTAMP,
          isOwner: false,
          permissions: ['READ'],
        },
        {
          __typename: 'SharedProfile',
          profileId: 'PROFILE#s1',
          ownerAccountId: 'acct-9',
          sellerName: 'Shared Write',
          createdAt: TIMESTAMP,
          updatedAt: TIMESTAMP,
          isOwner: false,
          permissions: ['WRITE'],
        },
      ],
    );
    expect(merged).toHaveLength(2);
    expect(merged[0].sellerName).toBe('Scout Alpha');
    expect(merged[1]).toMatchObject({ profileId: 'PROFILE#s1', isOwner: false });
  });
});

describe('unitCampaignJoin lookup outcome', () => {
  test('resolveLookupOutcome surfaces errors, NOT_FOUND errors, not-found data, and found campaigns', () => {
    const errored = resolveLookupOutcome(undefined, new Error('Lookup service unavailable'));
    expect(errored).toEqual({ info: null, message: 'Lookup service unavailable' });

    const notFoundErr = new CombinedGraphQLErrors({
      errors: [{ message: 'Unit campaign not found', extensions: { errorCode: 'NOT_FOUND' } }],
    });
    const notFoundFromErr = resolveLookupOutcome(undefined, notFoundErr);
    expect(notFoundFromErr.info).toBeNull();
    expect(notFoundFromErr.message).toMatch(/couldn't find/i);

    const notFound = resolveLookupOutcome({ unitCampaignJoinInfo: null }, undefined);
    expect(notFound.info).toBeNull();
    expect(notFound.message).toMatch(/couldn't find/i);

    // No data at all (query never ran) also reads as not-found, never a crash.
    const empty = resolveLookupOutcome(undefined, undefined);
    expect(empty.info).toBeNull();

    const found = resolveLookupOutcome({ unitCampaignJoinInfo: baseJoinInfo }, undefined);
    expect(found).toEqual({ info: baseJoinInfo, message: '' });
  });
});

describe('unitCampaignJoin join-eligibility gates', () => {
  test('hasActiveCampaign and isSelectionReady gate the join button', () => {
    expect(hasActiveCampaign(null)).toBe(false);
    expect(hasActiveCampaign(baseJoinInfo)).toBe(true);
    expect(hasActiveCampaign({ ...baseJoinInfo, isActive: false })).toBe(false);

    expect(isSelectionReady(baseJoinInfo, 'p1', 'c1')).toBe(true);
    expect(isSelectionReady(null, 'p1', 'c1')).toBe(false);
    expect(isSelectionReady(baseJoinInfo, '', 'c1')).toBe(false);
    expect(isSelectionReady(baseJoinInfo, 'p1', '')).toBe(false);
    expect(isSelectionReady({ ...baseJoinInfo, isActive: false }, 'p1', 'c1')).toBe(false);
  });

  test('isJoinDisabled waits for idle state and a complete selection', () => {
    expect(isJoinDisabled(false, false, true)).toBe(false);
    expect(isJoinDisabled(true, false, true)).toBe(true);
    expect(isJoinDisabled(false, true, true)).toBe(true);
    expect(isJoinDisabled(false, false, false)).toBe(true);
  });

  test('isLookupDisabled waits for idle state and a non-empty code', () => {
    expect(isLookupDisabled(false, 'JOIN123')).toBe(false);
    expect(isLookupDisabled(true, 'JOIN123')).toBe(true);
    expect(isLookupDisabled(false, '   ')).toBe(true);
  });

  test('isJoinSelectionReady additionally requires a verified code and a catalog match', () => {
    const campaignId = profileCampaign.campaignId;
    expect(isJoinSelectionReady(baseJoinInfo, 'p1', campaignId, 'JOIN123', [profileCampaign])).toBe(true);
    // Unverified code (lookup never succeeded) blocks the join.
    expect(isJoinSelectionReady(baseJoinInfo, 'p1', campaignId, '', [profileCampaign])).toBe(false);
    // A campaign on a different catalog never counts as ready.
    const otherCatalog = { ...profileCampaign, catalogId: 'CATALOG#other' };
    expect(isJoinSelectionReady(baseJoinInfo, 'p1', campaignId, 'JOIN123', [otherCatalog])).toBe(false);
    // Inactive campaigns block the join regardless of the rest.
    expect(
      isJoinSelectionReady({ ...baseJoinInfo, isActive: false }, 'p1', campaignId, 'JOIN123', [profileCampaign]),
    ).toBe(false);
  });
});

describe('unitCampaignJoin descriptive copy', () => {
  test('describe helpers format the unit, campaign, profile, and status lines', () => {
    expect(describeUnitLine(baseJoinInfo)).toBe('Pack 124 · Springfield, IL');
    expect(describeCampaignLine(baseJoinInfo)).toBe("Fall 2026 (2026) · 2026 Trail's End");
    expect(describeCampaignLine({ ...baseJoinInfo, catalogName: null })).toBe('Fall 2026 (2026)');
    expect(describeProfileOption(ownedProfile)).toBe('Scout Alpha (Owner)');
    expect(describeProfileOption(writeSharedProfile)).toBe('Scout Beta (Shared)');
    expect(describeCampaignOption(profileCampaign)).toBe('Fall Fundraiser (2026)');
    expect(describeStatusLine(baseJoinInfo)).toBe('Status: Active');
    expect(describeStatusLine({ ...baseJoinInfo, isActive: false })).toBe('Status: Inactive');
  });

  test('extractCampaigns tolerates missing responses and returns the list', () => {
    expect(extractCampaigns(undefined)).toEqual([]);
    expect(extractCampaigns(null)).toEqual([]);
    const response: GqlListCampaignsByProfileQuery = {
      __typename: 'Query',
      listCampaignsByProfile: { __typename: 'CampaignConnection', campaigns: [profileCampaign], nextToken: null },
    };
    expect(extractCampaigns(response)).toEqual([profileCampaign]);
  });

  test('buildJoinSuccessMessage names the campaign when echoed back', () => {
    expect(buildJoinSuccessMessage('Fall 2026')).toBe('Successfully joined Fall 2026!');
    expect(buildJoinSuccessMessage(null)).toBe('Successfully joined the unit campaign!');
    expect(buildJoinSuccessMessage(undefined)).toBe('Successfully joined the unit campaign!');
  });
});

describe('unitCampaignJoin catalog matching', () => {
  test('normalizeCatalogId, match detection, and mismatch copy', () => {
    const otherCatalogCampaign = { ...profileCampaign, catalogId: 'CATALOG#cat-other' };
    const unprefixedMatchCampaign = { ...profileCampaign, catalogId: 'cat1' };

    expect(normalizeCatalogId('cat1')).toBe('CATALOG#cat1');
    expect(normalizeCatalogId('  CATALOG#cat1  ')).toBe('CATALOG#cat1');
    expect(normalizeCatalogId(null)).toBe('');

    expect(isCampaignCatalogMatch(profileCampaign, baseJoinInfo)).toBe(true);
    expect(isCampaignCatalogMatch(unprefixedMatchCampaign, baseJoinInfo)).toBe(true);
    expect(isCampaignCatalogMatch(otherCatalogCampaign, baseJoinInfo)).toBe(false);
    expect(isCampaignCatalogMatch(otherCatalogCampaign, null)).toBe(true);
    expect(isCampaignCatalogMatch(otherCatalogCampaign, { ...baseJoinInfo, catalogId: '' })).toBe(true);

    expect(describeCampaignOption(otherCatalogCampaign, false)).toBe('Fall Fundraiser (2026) (different catalog)');
    expect(hasNoMatchingCampaigns([], baseJoinInfo)).toBe(false);
    expect(hasNoMatchingCampaigns([profileCampaign, otherCatalogCampaign], baseJoinInfo)).toBe(false);
    expect(hasNoMatchingCampaigns([otherCatalogCampaign], baseJoinInfo)).toBe(true);

    expect(noMatchingCatalogMessage(baseJoinInfo)).toContain("2026 Trail's End");
    expect(noMatchingCatalogMessage({ ...baseJoinInfo, catalogName: null })).toContain('CATALOG#cat1');

    expect(selectedCampaignMatchesCatalog([profileCampaign], profileCampaign.campaignId, baseJoinInfo)).toBe(true);
    expect(
      selectedCampaignMatchesCatalog([otherCatalogCampaign], otherCatalogCampaign.campaignId, baseJoinInfo),
    ).toBe(false);
    expect(selectedCampaignMatchesCatalog([profileCampaign], 'missing', baseJoinInfo)).toBe(false);
  });
});

describe('unitCampaignJoin create-campaign path', () => {
  test('needsCampaignCreation is true for zero campaigns and for all-mismatched catalogs only', () => {
    const otherCatalogCampaign = { ...profileCampaign, catalogId: 'CATALOG#cat-other' };
    expect(needsCampaignCreation([], baseJoinInfo)).toBe(true);
    expect(needsCampaignCreation([otherCatalogCampaign], baseJoinInfo)).toBe(true);
    expect(needsCampaignCreation([profileCampaign], baseJoinInfo)).toBe(false);
    expect(needsCampaignCreation([otherCatalogCampaign, profileCampaign], baseJoinInfo)).toBe(false);
  });

  test('shouldOfferCampaignCreation needs a selected profile plus an active unit campaign', () => {
    // No profile selected: never offered (creating a campaign needs a profile to own it).
    expect(shouldOfferCampaignCreation(false, baseJoinInfo)).toBe(false);
    expect(shouldOfferCampaignCreation(false, null)).toBe(false);
    // Profile selected but no lookup yet, or an inactive unit campaign: not offered.
    expect(shouldOfferCampaignCreation(true, null)).toBe(false);
    expect(shouldOfferCampaignCreation(true, { ...baseJoinInfo, isActive: false })).toBe(false);
    // Profile selected + active campaign: offered. This is independent of whether a
    // matching campaign already exists — that one may be bound to another unit
    // campaign and refuse the join, so Create must stay available as the way out.
    expect(shouldOfferCampaignCreation(true, baseJoinInfo)).toBe(true);
  });

  test('create dialog defaults name and year to the unit campaign', () => {
    expect(defaultCreateCampaignName(baseJoinInfo)).toBe('Fall 2026');
    expect(defaultCreateCampaignName(null)).toBe('');
    expect(defaultCreateCampaignYear(baseJoinInfo, 2020)).toBe(2026);
    // An out-of-range unit-campaign year falls back to the provided year.
    expect(defaultCreateCampaignYear({ ...baseJoinInfo, campaignYear: 1999 }, 2026)).toBe(2026);
    expect(defaultCreateCampaignYear(null, 2026)).toBe(2026);
  });

  test('validateCreateCampaignForm requires a name and an in-range year', () => {
    expect(validateCreateCampaignForm('Fall 2026', 2026)).toBeNull();
    expect(validateCreateCampaignForm('  Fall 2026  ', 2026)).toBeNull();
    expect(validateCreateCampaignForm('', 2026)).toBe('Campaign name is required');
    expect(validateCreateCampaignForm('   ', 2026)).toBe('Campaign name is required');
    expect(validateCreateCampaignForm('Fall 2026', 1999)).toMatch(/between/);
    expect(validateCreateCampaignForm('Fall 2026', 2999)).toMatch(/between/);
  });
});

describe('unitCampaignJoin canonical invite URL', () => {
  test('buildJoinInviteUrl anchors the code at the origin and collapses trailing slashes', () => {
    expect(buildJoinInviteUrl('https://dev.kernelworx.app', 'ABCD2345')).toBe(
      'https://dev.kernelworx.app/join?code=ABCD2345',
    );
    expect(buildJoinInviteUrl('https://dev.kernelworx.app///', ' ABCD2345 ')).toBe(
      'https://dev.kernelworx.app/join?code=ABCD2345',
    );
  });

  test('buildJoinInviteUrl percent-encodes the code so the URL stays canonical', () => {
    // Join codes come from an unambiguous alphanumeric alphabet, but the
    // encoder keeps a hand-typed odd code from breaking the QR payload.
    expect(buildJoinInviteUrl('https://x.test', 'A B#1')).toBe('https://x.test/join?code=A%20B%231');
  });
});
