/**
 * Tests for useShowAndSellAccess and grantShowAndSellAccessInCache.
 *
 * The gate hook reads `MyShowAndSellAccess` (skipped entirely without an
 * account, a silent "no access" on error, true for either eligibility flag)
 * and the grant stamper merges one-way `true` patches over the cached flags,
 * so in-session grants land without racing the DynamoDB GSI behind the query
 * and stamping one flag never clears the other.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { createElement, type ReactNode } from 'react';
import { renderHook, waitFor, act } from '@testing-library/react';
import { MockedProvider } from '@apollo/client/testing/react';
import type { MockedResponse } from '@apollo/client/testing';
import { InMemoryCache } from '@apollo/client';
import type { ApolloCache } from '@apollo/client';
import { MY_SHOW_AND_SELL_ACCESS } from '../../src/lib/unitGraphql';
import {
  useShowAndSellAccess,
  grantShowAndSellAccessInCache,
} from '../../src/hooks/useShowAndSellAccess';
import type { GqlMyShowAndSellAccessQuery } from '../../src/types';

/** One `MyShowAndSellAccess` data fixture for the two eligibility flags. */
const accessData = (
  isUnitAdmin: boolean,
  hasJoinedScoutCampaign: boolean,
): GqlMyShowAndSellAccessQuery => ({
  myShowAndSellAccess: { __typename: 'ShowAndSellAccess', isUnitAdmin, hasJoinedScoutCampaign },
});

const accessMock = (isUnitAdmin: boolean, hasJoinedScoutCampaign: boolean): MockedResponse => ({
  request: { query: MY_SHOW_AND_SELL_ACCESS },
  result: { data: accessData(isUnitAdmin, hasJoinedScoutCampaign) },
});

const accessErrorMock: MockedResponse = {
  request: { query: MY_SHOW_AND_SELL_ACCESS },
  error: new Error('access query unavailable'),
};

/** Reads the gated query straight out of a cache (null when never written). */
const readAccess = (cache: ApolloCache) =>
  cache.readQuery<GqlMyShowAndSellAccessQuery>({ query: MY_SHOW_AND_SELL_ACCESS });

/** Wraps the hook in a MockedProvider bound to the test's own cache. */
const makeWrapper = (mocks: MockedResponse[], cache: ApolloCache) =>
  ({ children }: { children: ReactNode }) =>
    createElement(MockedProvider, { mocks, cache }, children);

/** MockedLink settles with a randomized 20-50ms delay, so absence assertions
 * flush past the maximum delay (plus margin) instead of racing the query. */
const settleMockedQueries = async () => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 100));
  });
};

describe('grantShowAndSellAccessInCache', () => {
  it('writes both flags on a cold cache, defaulting the unstamped one to false', () => {
    const cache = new InMemoryCache();

    grantShowAndSellAccessInCache(cache, { isUnitAdmin: true });

    expect(readAccess(cache)).toEqual({
      myShowAndSellAccess: {
        __typename: 'ShowAndSellAccess',
        isUnitAdmin: true,
        hasJoinedScoutCampaign: false,
      },
    });
  });

  it('preserves a cached isUnitAdmin while stamping hasJoinedScoutCampaign', () => {
    const cache = new InMemoryCache();
    cache.writeQuery<GqlMyShowAndSellAccessQuery>({
      query: MY_SHOW_AND_SELL_ACCESS,
      data: accessData(true, false),
    });

    grantShowAndSellAccessInCache(cache, { hasJoinedScoutCampaign: true });

    expect(readAccess(cache)).toEqual({
      myShowAndSellAccess: {
        __typename: 'ShowAndSellAccess',
        isUnitAdmin: true,
        hasJoinedScoutCampaign: true,
      },
    });
  });

  it('preserves a cached hasJoinedScoutCampaign while stamping isUnitAdmin', () => {
    const cache = new InMemoryCache();
    cache.writeQuery<GqlMyShowAndSellAccessQuery>({
      query: MY_SHOW_AND_SELL_ACCESS,
      data: accessData(false, true),
    });

    grantShowAndSellAccessInCache(cache, { isUnitAdmin: true });

    expect(readAccess(cache)).toEqual({
      myShowAndSellAccess: {
        __typename: 'ShowAndSellAccess',
        isUnitAdmin: true,
        hasJoinedScoutCampaign: true,
      },
    });
  });
});

describe('useShowAndSellAccess', () => {
  beforeEach(() => {
    // A failed access query is a silent "no access" by design (errorPolicy
    // 'all'); keep the expected Apollo error log out of the test output.
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  it('stays false and never fires the query when disabled', async () => {
    const cache = new InMemoryCache();
    const { result } = renderHook(() => useShowAndSellAccess(false), {
      wrapper: makeWrapper([accessMock(true, true)], cache),
    });

    await settleMockedQueries();

    expect(result.current).toBe(false);
    // The skip is real: the granting mock was never consumed, so nothing
    // ever landed in the cache.
    expect(readAccess(cache)).toBeNull();
  });

  it('returns false when the access query errors', async () => {
    const cache = new InMemoryCache();
    const { result } = renderHook(() => useShowAndSellAccess(true), {
      wrapper: makeWrapper([accessErrorMock], cache),
    });

    await settleMockedQueries();

    expect(result.current).toBe(false);
  });

  it('returns false when both eligibility flags are false', async () => {
    const cache = new InMemoryCache();
    const { result } = renderHook(() => useShowAndSellAccess(true), {
      wrapper: makeWrapper([accessMock(false, false)], cache),
    });

    await waitFor(() => {
      expect(readAccess(cache)).not.toBeNull();
    });

    expect(result.current).toBe(false);
  });

  it('returns true for a unit admin', async () => {
    const cache = new InMemoryCache();
    const { result } = renderHook(() => useShowAndSellAccess(true), {
      wrapper: makeWrapper([accessMock(true, false)], cache),
    });

    await waitFor(() => {
      expect(result.current).toBe(true);
    });
  });

  it('returns true for a joined scout campaign member', async () => {
    const cache = new InMemoryCache();
    const { result } = renderHook(() => useShowAndSellAccess(true), {
      wrapper: makeWrapper([accessMock(false, true)], cache),
    });

    await waitFor(() => {
      expect(result.current).toBe(true);
    });
  });

  it('updates reactively when a grant is stamped into the cache', async () => {
    const cache = new InMemoryCache();
    const { result } = renderHook(() => useShowAndSellAccess(true), {
      wrapper: makeWrapper([accessMock(false, false)], cache),
    });

    await waitFor(() => {
      expect(readAccess(cache)).not.toBeNull();
    });
    expect(result.current).toBe(false);

    act(() => {
      grantShowAndSellAccessInCache(cache, { isUnitAdmin: true });
    });

    await waitFor(() => {
      expect(result.current).toBe(true);
    });
  });

  it('reads a stamped grant from cache without re-fetching when revalidateOnMount is omitted', async () => {
    const cache = new InMemoryCache();
    grantShowAndSellAccessInCache(cache, { isUnitAdmin: true });
    // Even if a lagging backend would still report false, a secondary mount
    // (such as navigating back to HomePage) uses cache-first and must never
    // fire a network read that overwrites the stamped grant.
    const laggingSpy = vi.fn(() => ({ data: accessData(false, false) }));
    const laggingMock: MockedResponse = {
      request: { query: MY_SHOW_AND_SELL_ACCESS },
      result: laggingSpy,
    };

    const { result } = renderHook(() => useShowAndSellAccess(true), {
      wrapper: makeWrapper([laggingMock], cache),
    });

    await settleMockedQueries();

    expect(result.current).toBe(true);
    expect(laggingSpy).not.toHaveBeenCalled();
    expect(readAccess(cache)?.myShowAndSellAccess.isUnitAdmin).toBe(true);
  });

  it('revalidates against the network on mount when revalidateOnMount is true', async () => {
    const cache = new InMemoryCache();
    cache.writeQuery<GqlMyShowAndSellAccessQuery>({
      query: MY_SHOW_AND_SELL_ACCESS,
      data: accessData(true, false),
    });

    const { result } = renderHook(
      () => useShowAndSellAccess(true, { revalidateOnMount: true }),
      {
        wrapper: makeWrapper([accessMock(false, false)], cache),
      },
    );

    // Serves the cached value immediately, then updates once the revalidation lands.
    expect(result.current).toBe(true);
    await waitFor(() => {
      expect(result.current).toBe(false);
    });
  });
});
